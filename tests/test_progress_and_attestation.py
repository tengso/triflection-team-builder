import io
import json
import os
import sqlite3
import sys
import threading
import uuid
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from conftest import message

from team_builder import agy_acp, attestation, worker
from team_builder.dashboard_observe import Observer, gateway
from team_builder.nostr import attestation as sign_attestation
from team_builder.nostr import key, public, verify_attestation
from team_builder.runtime import render as runtime_render
from team_builder.server import serve
from team_builder.storage import private_write


def test_verify_attestation_checks_schnorr_signature_and_owner():
    owner_sec = key()
    other_sec = key()
    agent_pub = public(key())
    tag = sign_attestation(owner_sec, agent_pub)
    assert verify_attestation(tag, agent_pub, expected_owner=public(owner_sec))
    assert not verify_attestation(tag, agent_pub, expected_owner=public(other_sec))
    assert not verify_attestation(tag, public(key()), expected_owner=public(owner_sec))
    assert not verify_attestation(["auth", tag[1], "kind=0", tag[3]], agent_pub)
    assert not verify_attestation(
        ["auth", tag[1], "", "0" * 128], agent_pub, expected_owner=public(owner_sec)
    )


def test_worker_tracks_active_tasks_tool_calls_idle_timeout_and_relay_observer(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(worker, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(worker, "process_start_time", lambda _pid: 99)
    gw = worker.Gateway()
    capsys.readouterr()

    ch = str(uuid.uuid4())
    gw.handle_line("INFO buzz_acp: connected to relay at ws://relay:3000\n")
    gw.handle_line(
        f"INFO pool::prompt: turn starting for channel {ch} (conversation)\n"
    )
    state = json.loads((tmp_path / "gateway_state.json").read_text())
    assert state["active_tasks"] == 1

    # Mission Control's gateway() helper surfaces active_tasks when responsive.
    agents_root = tmp_path.parent.parent.parent
    agent_home = tmp_path / "agents/ada/home/.team-builder"
    agent_home.mkdir(parents=True)
    private_write(
        agent_home / "gateway_state.json",
        {
            **state,
            "platforms": {"buzz": {"state": "connected", "writer_pid": 9}},
        },
    )
    observed_gw = gateway(tmp_path, "ada", {"status": "running"})
    assert observed_gw["responsive"] is True
    assert observed_gw["active_tasks"] == 1
    assert agents_root is not None

    # Tool calls are sanitized before entering state.db.
    gw.handle_line(
        "2026-12-29T10:00:00Z INFO acp::tool: tool_call: Run pytest Authorization: Bearer ghp_secretToken12345 (execute)\n"
    )
    gw.handle_line(f"INFO pool::prompt: turn cancelled for channel {ch}\n")
    state_after_cancel = json.loads((tmp_path / "gateway_state.json").read_text())
    assert state_after_cancel["active_tasks"] == 0

    gw.handle_line(f"INFO pool::prompt: turn starting for channel {ch}\n")
    gw.handle_line(f"INFO pool::prompt: turn delivered Buzz events for channel {ch}\n")
    state_after_done = json.loads((tmp_path / "gateway_state.json").read_text())
    assert state_after_done["active_tasks"] == 0

    rows = (
        sqlite3.connect(tmp_path / "state.db")
        .execute("SELECT session_id, role, tool_name FROM messages ORDER BY id")
        .fetchall()
    )
    assert rows[0] == (ch, "user", None)
    assert rows[1][0] == ch and rows[1][1] == "tool"
    assert "ghp_secretToken12345" not in rows[1][2]
    assert "[redacted]" in rows[1][2] and "(execute)" in rows[1][2]
    assert rows[2:] == [(ch, "user", None), (ch, "assistant", None)]

    # Gateway argv defaults --idle-timeout to 5400 (< max_turn_duration 7200),
    # clamps >= max_turn values safely, and enables --relay-observer
    # automatically only when BUZZ_AUTH_TAG is signed by TEAM_BUILDER_OWNER.
    managed = tmp_path / "managed"
    managed.mkdir()
    human_owner = "a" * 64
    coa_owner = "b" * 64
    argv_coa_owned = worker.build_gateway_argv(
        ["/bin/worker", "agy-acp"],
        tmp_path,
        managed,
        {
            "TEAM_BUILDER_OWNER": human_owner,
            "BUZZ_AUTH_TAG": json.dumps(["auth", coa_owner, "", "sig"]),
        },
    )
    assert "--idle-timeout" in argv_coa_owned
    assert argv_coa_owned[argv_coa_owned.index("--idle-timeout") + 1] == "5400"
    assert "--relay-observer" not in argv_coa_owned

    argv_clamped = worker.build_gateway_argv(
        ["/bin/worker", "agy-acp"],
        tmp_path,
        managed,
        {
            "TEAM_BUILDER_OWNER": human_owner,
            "BUZZ_AUTH_TAG": json.dumps(["auth", coa_owner, "", "sig"]),
            "BUZZ_ACP_IDLE_TIMEOUT": "7200",
        },
    )
    assert argv_clamped[argv_clamped.index("--idle-timeout") + 1] == "7140"

    argv_human_owned = worker.build_gateway_argv(
        ["/bin/worker", "agy-acp"],
        tmp_path,
        managed,
        {
            "TEAM_BUILDER_OWNER": human_owner,
            "BUZZ_AUTH_TAG": json.dumps(["auth", human_owner, "", "sig"]),
        },
    )
    assert "--relay-observer" in argv_human_owned

    argv_opted_out = worker.build_gateway_argv(
        ["/bin/worker", "agy-acp"],
        tmp_path,
        managed,
        {
            "TEAM_BUILDER_OWNER": human_owner,
            "BUZZ_AUTH_TAG": json.dumps(["auth", human_owner, "", "sig"]),
            "BUZZ_ACP_RELAY_OBSERVER": "false",
            "BUZZ_ACP_IDLE_TIMEOUT": "3600",
        },
    )
    assert "--relay-observer" not in argv_opted_out
    assert argv_opted_out[argv_opted_out.index("--idle-timeout") + 1] == "3600"


def test_worker_prepare_adds_long_task_progress_note_for_non_agy(tmp_path, monkeypatch):
    home = tmp_path / "home"
    state = home / ".team-builder"
    managed = tmp_path / "managed"
    private_write(managed / "SOUL.md", b"You are Scout.")
    private_write(
        managed / "harness.json",
        {
            "harness": "codex",
            "model": "gpt-5",
            "provider": "openrouter",
            "key_env": "OPENROUTER_API_KEY",
            "mcp_servers": {},
        },
    )
    private_write(managed / "skills.json", {})
    monkeypatch.setenv("TEAM_BUILDER_HARNESS", "codex")
    monkeypatch.setattr(worker, "home_dir", lambda: home)
    monkeypatch.setattr(worker, "state_dir", lambda: state)
    worker.prepare(managed, {"HOME": str(home), "OPENROUTER_API_KEY": "k"})
    prepared = (state / "SOUL.md").read_text()
    assert "buzz users set-status" in prepared
    assert "buzz messages edit" in prepared
    assert (managed / "SOUL.md").read_text() == "You are Scout."


def test_extract_turn_target_handles_threads_top_level_and_steered_events():
    ch = "d5a99dd3-87ec-52a7-a16e-76e2e6b17bce"
    root_ev = "8" * 64
    steer_ev = "9" * 64
    prompt_text = f"""<context>
Scope: thread
Channel: Dragon Den (#{ch})
IMPORTANT: For ordinary replies in this turn, use `--reply-to {root_ev}` on `buzz messages send`
</context>
<new-message-arrived-while-you-were-working>
Event ID: {steer_ev}
Tags: [["h","{ch}"],["e","{root_ev}","","reply"]]
</new-message-arrived-while-you-were-working>"""
    assert agy_acp.extract_turn_target(
        {"prompt": [{"type": "text", "text": prompt_text}]}
    ) == (ch, root_ev)

    top_level = f"""<context>
Channel: General (#{ch})
</context>
<buzz-event>
Event ID: {steer_ev}
</buzz-event>"""
    assert agy_acp.extract_turn_target({"prompt": top_level}) == (ch, steer_ev)


def test_progress_tracker_short_turn_silent_and_long_turn_updates_card_and_status():
    now = [100.0]
    calls = []
    card_id = "e" * 64

    def fake_buzz(argv, stdin_text=None):
        calls.append((list(argv), stdin_text))
        if argv[:3] == ["buzz", "messages", "send"]:
            return 0, json.dumps({"accepted": True, "event_id": card_id})
        return 0, "{}"

    tracker = agy_acp.ProgressTracker(
        buzz_runner=fake_buzz,
        clock=lambda: now[0],
        enabled=True,
        status_delay=10.0,
        card_delay=25.0,
        status_interval=15.0,
        card_interval=20.0,
        tick_interval=60.0,
    )
    ch = "d5a99dd3-87ec-52a7-a16e-76e2e6b17bce"
    reply_to = "a" * 64
    prompt_params = {
        "prompt": [
            {
                "type": "text",
                "text": f'Tags: [["h","{ch}"]]\nEvent ID: {reply_to}\n',
            }
        ]
    }
    try:
        # 1. Quick turn (< 10s, no multi-step plan) produces zero buzz calls.
        tracker.start_turn(1, prompt_params)
        now[0] += 3.0
        tracker.on_update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "t1",
                "title": "Read README.md",
                "kind": "read",
            }
        )
        tracker.sync()
        tracker.finish_turn(1, ok=True)
        tracker.sync()
        assert calls == []

        # 2. Long multi-step turn publishes status + 1 card, edits in place, redacts secrets, and clears.
        tracker.start_turn(2, prompt_params)
        tracker.on_update(
            {
                "sessionUpdate": "plan",
                "entries": [
                    {"content": "Inspect PR diff", "status": "done"},
                    {
                        "content": "Run VM integration tests token=ghp_superSecret999",
                        "status": "in_progress",
                    },
                    {"content": "Post review summary", "status": "pending"},
                ],
            }
        )
        tracker.on_update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "t2",
                "title": "Run pytest suite sk-projSecret12345",
                "kind": "execute",
            }
        )
        tracker.sync()
        # Multi-step plan triggers profile status immediately even before 25s card delay.
        assert len(calls) == 1
        assert calls[0][0][:3] == ["buzz", "users", "set-status"]
        assert "[2/3]" in calls[0][0][-1]
        assert "ghp_superSecret999" not in calls[0][0][-1]
        assert "[redacted]" in calls[0][0][-1]

        # Advance past card_delay (30s): posts one thread progress card.
        now[0] += 30.0
        tracker.sync()
        sends = [c for c in calls if c[0][:3] == ["buzz", "messages", "send"]]
        assert len(sends) == 1
        assert sends[0][0] == [
            "buzz",
            "messages",
            "send",
            "--channel",
            ch,
            "--reply-to",
            reply_to,
            "--content",
            "-",
        ]
        assert "⏳ **Working on request**" in sends[0][1]
        assert "- [x] Inspect PR diff" in sends[0][1]
        assert "- [▶] Run VM integration tests [redacted]" in sends[0][1]
        assert "sk-projSecret12345" not in sends[0][1]

        # Advance another 25s during a long silent pytest run: edits the SAME card in place.
        now[0] += 25.0
        tracker.on_update(
            {
                "sessionUpdate": "plan",
                "entries": [
                    {"content": "Inspect PR diff", "status": "done"},
                    {"content": "Run VM integration tests", "status": "done"},
                    {"content": "Post review summary", "status": "in_progress"},
                ],
            }
        )
        # Internal reply delivery tools do not pollute current_tool.
        tracker.on_update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "t3",
                "title": "Write /work/.buzz-reply.md",
                "kind": "edit",
            }
        )
        tracker.sync()
        edits = [c for c in calls if c[0][:3] == ["buzz", "messages", "edit"]]
        assert len(edits) == 1
        assert edits[0][0][4] == card_id
        # edit takes the text as the argument: the buzz CLI's `edit` has no stdin form,
        # so "--content -" posted a literal "-" (rendered as a bare "•", 2026-12-30)
        assert edits[0][0][5] == "--content" and edits[0][1] is None
        assert "- [▶] Post review summary" in edits[0][0][6]
        assert ".buzz-reply.md" not in edits[0][0][6]

        # Finish turn: clears NIP-38 profile status and writes final completed Work log edit.
        now[0] += 5.0
        tracker.finish_turn(2, ok=True)
        tracker.sync()
        assert calls[-2][0] == ["buzz", "users", "set-status", "--clear"]
        assert calls[-1][0][:5] == ["buzz", "messages", "edit", "--event", card_id]
        assert "✅ **Work log** *(completed in 1m 00s)*" in calls[-1][0][6]
        assert all(
            c[0][6] != "-" for c in calls if c[0][:3] == ["buzz", "messages", "edit"]
        )

        # 3. If the agent itself sends a Buzz message early, no competing progress card is posted.
        calls.clear()
        tracker.start_turn(3, prompt_params)
        tracker.on_update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "t4",
                "title": "Send early status",
                "rawInput": {"CommandLine": "buzz messages send --channel x"},
            }
        )
        now[0] += 40.0
        tracker.sync()
        assert not any(c[0][:3] == ["buzz", "messages", "send"] for c in calls)
        tracker.finish_turn(3, ok=False)
    finally:
        tracker.close()


def test_agy_acp_serve_drives_progress_tracker_end_to_end(tmp_path):
    mock_server = tmp_path / "mock_agy_turn.py"
    mock_server.write_text(
        """import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    m = msg.get("method")
    if m == "session/new":
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"sessionId": "s-1", "models": {"currentModelId": "gemini-4-neon-high"}}}), flush=True)
    elif m == "session/prompt":
        print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {"sessionUpdate": "plan", "entries": [{"content": "Step A", "status": "in_progress"}, {"content": "Step B", "status": "pending"}]}}}), flush=True)
        print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {"sessionUpdate": "tool_call", "toolCallId": "tc1", "title": "Check PR diff", "kind": "execute"}}}), flush=True)
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"stopReason": "end_turn"}}), flush=True)
"""
    )
    managed = tmp_path / "managed"
    state = tmp_path / "state"
    private_write(managed / "harness.json", {"model": "gemini-4-neon-high"})
    private_write(state / "SOUL.md", b"You are Dragon.")

    calls = []
    tracker = agy_acp.ProgressTracker(
        buzz_runner=lambda argv, stdin_text=None: (
            calls.append((list(argv), stdin_text))
            or (0, json.dumps({"accepted": True, "event_id": "f" * 64}))
        ),
        enabled=True,
        status_delay=0.0,
        card_delay=0.0,
        status_interval=0.0,
        card_interval=0.0,
        tick_interval=0.01,
    )
    ch = "d5a99dd3-87ec-52a7-a16e-76e2e6b17bce"
    ev = "b" * 64
    requests = "\n".join(
        json.dumps(x)
        for x in [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "session/new",
                "params": {"cwd": "/work"},
            },
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "session/prompt",
                "params": {
                    "sessionId": "s-1",
                    "prompt": [
                        {
                            "type": "text",
                            "text": f'Tags: [["h","{ch}"]]\nEvent ID: {ev}',
                        }
                    ],
                },
            },
        ]
    )
    out = io.StringIO()
    assert (
        agy_acp.serve(
            [sys.executable, str(mock_server)],
            managed=managed,
            state=state,
            stdin=io.StringIO(requests + "\n"),
            stdout=out,
            tracker=tracker,
        )
        == 0
    )
    assert any(c[0] == ["buzz", "users", "set-status", "--clear"] for c in calls)


def test_owner_attestation_cli_http_boundary_observer_and_archive(
    manager, tmp_path, monkeypatch
):
    monkeypatch.setattr("os.chown", lambda *args: None)
    monkeypatch.setattr(manager, "launch", manager.__class__.launch.__get__(manager))
    manager.config["images"] = {"agy": "team-builder-agy:local"}
    assert (
        manager.execute(
            message(manager, "attest-setup"),
            [
                {"action": "create_channel", "id": "eng", "name": "Engineering"},
                {
                    "action": "create_agent",
                    "id": "dragon",
                    "name": "Dragon",
                    "instructions": "Review PRs",
                    "channels": ["eng"],
                    "harness": "agy",
                },
            ],
        )["state"]
        == "complete"
    )
    # Initially Dragon is COA-attested, while COA is human-owner-attested.
    inspected = {a["id"]: a for a in manager.inspect()["agents"]}
    assert inspected["coa"]["owner_attested"] is True
    assert inspected["dragon"]["owner_attested"] is False

    owner_key_file = tmp_path / "owner.key"
    private_write(owner_key_file, manager.owner_secret.encode())
    wrong_key_file = tmp_path / "wrong.key"
    private_write(wrong_key_file, key().encode())

    # Reject wrong owner key before touching relay or manager.
    with pytest.raises(ValueError, match="does not match"):
        attestation.attest_command(
            manager.root,
            "dragon",
            owner_key_file=str(wrong_key_file),
            non_interactive=True,
        )

    # Start the internal manager HTTP server to test /operator/attest-agent auth boundary.
    http_server = serve(manager, ("127.0.0.1", 0))
    threading.Thread(target=http_server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{http_server.server_port}"
        with httpx.Client(base_url=base, trust_env=False) as client:
            # COA's MCP bearer token is rejected on /operator/attest-agent.
            assert (
                client.post(
                    "/operator/attest-agent",
                    headers={"Authorization": "Bearer " + manager.secrets["token"]},
                    json={
                        "agent": "dragon",
                        "auth_tag": [],
                        "request_id": str(uuid.uuid4()),
                    },
                ).status_code
                == 403
            )

            def apply_via_http(payload):
                resp = client.post(
                    "/operator/attest-agent",
                    headers={
                        "Authorization": "Bearer "
                        + attestation.operator_token(manager.secrets)
                    },
                    json=payload,
                )
                assert resp.status_code == 200, resp.text
                return resp.json()

            # Reuse FakeBuzz from manager fixture so owner.replace(30177, ...) lands in FakeBuzz.
            def fake_buzz_factory(_origin, secret, relay, canonical_origin=None):
                return manager.actor(secret)

            output_lines = []
            req_id = str(uuid.uuid4())
            results = attestation.attest_command(
                manager.root,
                "dragon",
                owner_key_file=str(owner_key_file),
                request_id=req_id,
                non_interactive=True,
                buzz_factory=fake_buzz_factory,
                apply_fn=apply_via_http,
                out=output_lines.append,
            )
            assert len(results) == 1
            assert results[0]["agent"] == "dragon"
            assert results[0]["owner"] == manager.config["owner"]
            assert results[0]["relay_observer"] is True
            assert "relay-observer streaming enabled" in output_lines[0]

            # Idempotent retry with the same request_id returns the cached result.
            retry = apply_via_http(
                {
                    "agent": "dragon",
                    "auth_tag": sign_attestation(
                        manager.owner_secret, results[0]["pubkey"]
                    ),
                    "request_id": req_id,
                }
            )
            assert retry == results[0]
    finally:
        http_server.shutdown()
        http_server.server_close()

    # Verify managed env.json now carries human-owner BUZZ_AUTH_TAG -> enables --relay-observer.
    managed_env = json.loads(
        (manager.root / "agents/dragon/managed/env.json").read_text()
    )
    assert worker.is_human_owner_attested(managed_env) is True
    assert "--relay-observer" in worker.build_gateway_argv(
        ["/bin/worker", "agy-acp"],
        Path("/tmp"),
        manager.root / "agents/dragon/managed",
        managed_env,
    )
    inspected_after = {a["id"]: a for a in manager.inspect()["agents"]}
    assert inspected_after["dragon"]["owner_attested"] is True

    # Mission Control Observer verifies human-owner 30177 + kind:0 registration as present.
    engine = Mock(sample=lambda _: {"status": "running", "health": "healthy"})
    obs_dragon = Observer(manager, engine=engine, buzz=manager.buzz).resource(
        "agent", manager.resource("dragon", "agent")
    )[1]
    assert obs_dragon["owner"] == manager.config["owner"]
    assert obs_dragon["registration"]["status"] == "present"

    # Archiving a human-attested worker succeeds cleanly via the admin actor.
    assert (
        manager.execute(
            message(manager, "archive-dragon"),
            [{"action": "archive_agent", "id": "dragon"}],
        )["state"]
        == "complete"
    )
    assert manager.resource("dragon", "agent")["state"] == "archived"
    dragon_runtime = manager.buzz.head(10100, results[0]["pubkey"])
    assert dragon_runtime is not None
    assert json.loads(dragon_runtime["content"])["status"] == "offline"


def test_nip_oa_owner_materialization_and_kind_10100_runtime_profile(
    manager, monkeypatch
):
    from team_builder import attestation
    from team_builder.buzz import agent_profile
    from team_builder.nostr import attestation as sign_attestation

    monkeypatch.setattr("os.chown", lambda *args, **kwargs: None)

    with pytest.raises(ValueError, match="Invalid agent runtime status"):
        agent_profile("Bad", "busy")

    coa = manager.resource("coa", "agent")
    assert coa["owner_materialized"] == manager.config["owner"]
    coa_runtime = manager.buzz.head(10100, coa["pubkey"])
    assert coa_runtime is not None
    assert json.loads(coa_runtime["content"]) == {
        "name": "Chief of Agents",
        "agent_type": "agent",
        "channel_add_policy": "anyone",
        "status": "online",
    }

    # Simulate an upgraded pre-fix COA (already in relay_members without owner_materialized):
    # register_agent must remove_member -> publish kind:0 while absent from roster -> ensure_member.
    roster_states_on_publish = []
    real_actor = manager.actor

    def tracking_actor(secret, auth_tag=None):
        client = real_actor(secret, auth_tag)
        real_publish = client.publish

        def tracked_publish(event):
            roster_states_on_publish.append(
                (
                    event["kind"],
                    event["pubkey"],
                    event["pubkey"] in manager.buzz.roster(),
                )
            )
            return real_publish(event)

        client.publish = tracked_publish
        return client

    manager.actor = tracking_actor
    coa.pop("owner_materialized", None)
    manager.save_agent(coa)
    assert coa["pubkey"] in manager.buzz.roster()
    manager.register_agent(coa)

    coa_kind0_publishes = [
        in_roster
        for kind, pk, in_roster in roster_states_on_publish
        if kind == 0 and pk == coa["pubkey"]
    ]
    assert coa_kind0_publishes == [False]
    assert manager.buzz.roster()[coa["pubkey"]] == "member"
    assert (
        manager.resource("coa", "agent")["owner_materialized"]
        == manager.config["owner"]
    )

    # Idempotent second register_agent does not remove COA from relay_members again.
    remove_calls = []
    real_remove = manager.remove_member
    manager.remove_member = lambda pk, role="member": (
        remove_calls.append(pk),
        real_remove(pk, role),
    )[1]
    manager.register_agent(manager.resource("coa", "agent"))
    assert remove_calls == []
    manager.remove_member = real_remove

    # Unattested COA-created worker joins relay_members BEFORE publishing kind:0 so
    # first-write-wins users.agent_owner_pubkey is NOT locked to COA.
    roster_states_on_publish.clear()
    assert (
        manager.execute(
            message(manager, "create-worker"),
            [
                {"action": "create_channel", "id": "ops", "name": "Ops"},
                {
                    "action": "create_agent",
                    "id": "scout",
                    "name": "Scout",
                    "instructions": "Monitor systems.",
                    "channels": ["ops"],
                },
            ],
        )["state"]
        == "complete"
    )
    scout = manager.resource("scout", "agent")
    scout_kind0_publishes = [
        in_roster
        for kind, pk, in_roster in roster_states_on_publish
        if kind == 0 and pk == scout["pubkey"]
    ]
    assert scout_kind0_publishes == [True]
    assert "owner_materialized" not in scout
    assert (
        json.loads(manager.buzz.head(10100, scout["pubkey"])["content"])["status"]
        == "online"
    )

    # Stopping and restarting updates kind:10100 status between offline and online.
    assert (
        manager.execute(
            message(manager, "stop-scout"),
            [{"action": "stop_agent", "id": "scout"}],
        )["state"]
        == "complete"
    )
    assert (
        json.loads(manager.buzz.head(10100, scout["pubkey"])["content"])["status"]
        == "offline"
    )
    assert (
        manager.execute(
            message(manager, "start-scout"),
            [{"action": "start_agent", "id": "scout"}],
        )["state"]
        == "complete"
    )
    assert (
        json.loads(manager.buzz.head(10100, scout["pubkey"])["content"])["status"]
        == "online"
    )

    # Human-owner attestation temporarily removes scout from relay_members to materialize
    # users.agent_owner_pubkey via ViaOwner, then restores direct membership.
    owner_actor = manager.actor(manager.owner_secret)
    owner_actor.replace(
        30177,
        [["d", scout["pubkey"]]],
        json.dumps({"name": "Scout", "parallelism": 1, "respond_to": "anyone"}),
    )
    roster_states_on_publish.clear()
    attestation.configure(
        manager,
        "scout",
        sign_attestation(manager.owner_secret, scout["pubkey"]),
    )
    attested_kind0 = [
        in_roster
        for kind, pk, in_roster in roster_states_on_publish
        if kind == 0 and pk == scout["pubkey"]
    ]
    assert attested_kind0 == [False]
    assert manager.buzz.roster()[scout["pubkey"]] == "member"
    assert (
        manager.resource("scout", "agent")["owner_materialized"]
        == manager.config["owner"]
    )


def test_generic_acp_progress_shim_and_proxy_for_all_harnesses(tmp_path):
    from team_builder import acp_progress
    from team_builder.runtime import HARNESSES

    # 1. Every non-agy harness gets a basename-preserving shim; agy-acp is not double-wrapped.
    for name, spec in HARNESSES.items():
        wrapped = worker.prepare_acp_command(
            spec["acp"],
            tmp_path / name,
            {},
            python_executable=sys.executable,
        )
        if name == "agy":
            assert wrapped == spec["acp"]
        else:
            assert Path(wrapped[0]).name == Path(spec["acp"][0]).name
            assert wrapped[1:] == spec["acp"][1:]
            shim_body = Path(wrapped[0]).read_text()
            assert "-m team_builder.worker acp-proxy" in shim_body
            assert os.stat(wrapped[0]).st_mode & 0o777 == 0o700
        # buzz-acp rejects a separate "--acp" value as an unknown option of its own.
        argv = worker.build_gateway_argv(wrapped, tmp_path, tmp_path, {})
        assert "--agent-args=" + ",".join(spec["acp"][1:]) in argv

        # TEAM_BUILDER_PROGRESS=0 bypasses the shim cleanly.
        bypassed = worker.prepare_acp_command(
            spec["acp"],
            tmp_path / (name + "-off"),
            {"TEAM_BUILDER_PROGRESS": "0"},
        )
        assert bypassed == spec["acp"]

    # 2. Generic serve_proxy passes JSON-RPC byte-for-byte while driving ProgressTracker.
    mock_adapter = tmp_path / "mock_hermes_acp.py"
    mock_adapter.write_text(
        """import json, sys, time
for line in sys.stdin:
    msg = json.loads(line)
    m = msg.get("method")
    if m == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": 1}}), flush=True)
    elif m == "session/prompt":
        print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {"sessionUpdate": "plan", "entries": [{"content": "Audit schema", "status": "in_progress"}, {"content": "Write fix", "status": "pending"}]}}}), flush=True)
        print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "", "kind": "execute"}}}), flush=True)
        print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "title": "pytest tests/", "status": "in_progress"}}}), flush=True)
        time.sleep(0.06)
        print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed"}}}), flush=True)
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"stopReason": "end_turn"}}), flush=True)
"""
    )
    calls = []
    tracker = acp_progress.ProgressTracker(
        buzz_runner=lambda argv, stdin_text=None: (
            calls.append((list(argv), stdin_text))
            or (0, json.dumps({"accepted": True, "event_id": "d" * 64}))
        ),
        enabled=True,
        status_delay=0.0,
        card_delay=0.0,
        status_interval=0.0,
        card_interval=0.0,
        tick_interval=0.01,
    )
    ch = "cfea8524-d2ff-54ee-8082-7344b9e7fca6"
    ev = "c" * 64
    inbound = io.StringIO(
        "\n".join(
            json.dumps(x)
            for x in [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "session/prompt",
                    "params": {
                        "prompt": [
                            {
                                "type": "text",
                                "text": f"Channel: Ops (#{ch})\nEvent ID: {ev}\nRun tests",
                            }
                        ]
                    },
                },
            ]
        )
        + "\n"
    )
    outbound = io.StringIO()
    assert (
        acp_progress.serve_proxy(
            [sys.executable, str(mock_adapter)],
            stdin=inbound,
            stdout=outbound,
            tracker=tracker,
        )
        == 0
    )
    frames = [json.loads(line) for line in outbound.getvalue().splitlines() if line]
    assert frames[0]["id"] == 1 and frames[-1]["id"] == 2
    assert any(c[0][:3] == ["buzz", "users", "set-status"] for c in calls)
    assert any(c[0] == ["buzz", "users", "set-status", "--clear"] for c in calls)
    assert any(c[0][:3] == ["buzz", "messages", "send"] for c in calls)
    assert any(
        c[0][:3] == ["buzz", "messages", "edit"] and "✅ **Work log**" in c[0][6]
        for c in calls
    )


def test_pre_attested_pool_enables_relay_observer_by_default_for_all_harnesses(
    manager, tmp_path, monkeypatch
):
    from team_builder import attestation

    monkeypatch.setattr("os.chown", lambda *args, **kwargs: None)
    for h in ("pi", "codex", "opencode", "devin", "agy"):
        manager.config.setdefault("images", {})[h] = f"sha256:test-{h}"

    owner_key_file = tmp_path / "owner.key"
    owner_key_file.write_text(manager.owner_secret)
    os.chmod(owner_key_file, 0o600)

    def fake_buzz_factory(_origin, secret, relay, canonical_origin=None):
        return manager.actor(secret)

    def apply_direct(payload):
        return attestation.operator_apply(manager, **payload)

    # Top up 3 pre-attested slots via attest_command(--pool=3).
    out_lines = []
    pool_res = attestation.attest_command(
        manager.root,
        pool=3,
        owner_key_file=str(owner_key_file),
        non_interactive=True,
        buzz_factory=fake_buzz_factory,
        apply_fn=apply_direct,
        out=out_lines.append,
    )
    assert pool_res[0]["pooled"] == 3
    assert manager.inspect()["attested_pool_available"] == 3
    assert "Pre-attested 3 future agent slot(s)" in out_lines[0]

    # Verify registry operations audit table never stores pooled private keys,
    # secrets.json stays strictly flat {str: str}, and Redactor scrubs pooled keys.
    from team_builder.dashboard_observe import Redactor

    ops_dump = json.dumps(
        [
            dict(r)
            for r in manager.registry.db.execute("SELECT * FROM operations").fetchall()
        ]
    )
    pooled = attestation.read_pool(manager.root)
    assert len(pooled) == 3
    assert (manager.root / "attested_pool.json").stat().st_mode & 0o777 == 0o600
    raw_secrets = json.loads((manager.root / "secrets.json").read_text())
    assert all(isinstance(v, str) for v in raw_secrets.values())
    redactor = Redactor(manager.root)
    for slot in pooled:
        assert slot["secret"] not in ops_dump
        assert redactor.text(slot["secret"]) == "[redacted]"
    assert manager.owner_secret not in (manager.root / "secrets.json").read_text()
    assert manager.owner_secret not in (manager.root / "attested_pool.json").read_text()

    # Creating workers across different harnesses automatically consumes the pool,
    # making them human-owner-attested with --relay-observer enabled by default!
    assert (
        manager.execute(
            message(manager, "create-multi-harness-team"),
            [
                {"action": "create_channel", "id": "eng", "name": "Engineering"},
                {
                    "action": "create_agent",
                    "id": "hermes-bot",
                    "name": "Hermes Bot",
                    "instructions": "Hermes worker.",
                    "channels": ["eng"],
                    "harness": "hermes",
                },
                {
                    "action": "create_agent",
                    "id": "codex-bot",
                    "name": "Codex Bot",
                    "instructions": "Codex worker.",
                    "channels": ["eng"],
                    "harness": "codex",
                },
                {
                    "action": "create_agent",
                    "id": "agy-bot",
                    "name": "Agy Bot",
                    "instructions": "Agy worker.",
                    "channels": ["eng"],
                    "harness": "agy",
                },
            ],
        )["state"]
        == "complete"
    )
    assert manager.inspect()["attested_pool_available"] == 0
    inspected = {a["id"]: a for a in manager.inspect()["agents"]}
    for bot_id in ("hermes-bot", "codex-bot", "agy-bot"):
        assert inspected[bot_id]["owner_attested"] is True
        bot = manager.resource(bot_id, "agent")
        assert bot["owner_materialized"] == manager.config["owner"]
        assert (
            json.loads(manager.buzz.head(10100, bot["pubkey"])["content"])["status"]
            == "online"
        )
        _, _, env_map, _ = runtime_render(manager.config, manager.secrets, bot)
        assert worker.is_human_owner_attested(env_map) is True
        assert "--relay-observer" in worker.build_gateway_argv(
            ["/bin/shim", "acp"],
            tmp_path,
            tmp_path,
            env_map,
        )

    # When the pool is empty, creating another worker falls back cleanly to COA attestation,
    # and running `attest --all` attests it AND replenishes the pool to DEFAULT_POOL_SIZE (16)!
    assert (
        manager.execute(
            message(manager, "create-fallback-bot"),
            [
                {
                    "action": "create_agent",
                    "id": "pi-bot",
                    "name": "Pi Bot",
                    "instructions": "Pi worker.",
                    "channels": ["eng"],
                    "harness": "pi",
                }
            ],
        )["state"]
        == "complete"
    )
    assert {a["id"]: a for a in manager.inspect()["agents"]}["pi-bot"][
        "owner_attested"
    ] is False

    attestation.attest_command(
        manager.root,
        all_agents=True,
        owner_key_file=str(owner_key_file),
        non_interactive=True,
        buzz_factory=fake_buzz_factory,
        apply_fn=apply_direct,
        out=lambda _: None,
    )
    assert {a["id"]: a for a in manager.inspect()["agents"]}["pi-bot"][
        "owner_attested"
    ] is True
    assert manager.inspect()["attested_pool_available"] == attestation.DEFAULT_POOL_SIZE


def test_tool_labels_are_short_and_readable():
    from team_builder.acp_progress import _tool_label

    cmd = (
        "terminal: cd /work && /work/bin/beacon-intel news --ticker GOOGL "
        "--hours 720 --limit 80"
    )
    assert _tool_label(cmd, "execute") == (
        "Ran `beacon-intel news --ticker GOOGL --hours 720 --limit 80`"
    )
    assert _tool_label("read: /work/.googl.json", "read") == "Read `.googl.json`"
    assert (
        _tool_label("write: /work/.buzz-reply.md", "edit") == "Wrote `.buzz-reply.md`"
    )
    assert _tool_label("Web search: futu WAF", "") == "Web search `futu WAF`"
    assert _tool_label("", "fetch") == "Fetched"
    long = _tool_label("terminal: " + "x" * 200, "execute")
    assert long.endswith("…`") and len(long) < 80
    assert "sk-" not in _tool_label(
        "terminal: curl -H 'Authorization: Bearer sk-abc123456789'"
    )


def test_work_log_card_has_one_bullet_per_step_and_a_step_count():
    """Happy Valley 2026-12-30: each line read '- • `terminal: cd /work && /work/bin/…`'
    (Markdown bullet + literal bullet, long inline code wrapping into blocks)."""
    now = [100.0]
    calls = []

    def fake_buzz(argv, stdin_text=None):
        calls.append((list(argv), stdin_text))
        if argv[:3] == ["buzz", "messages", "send"]:
            return 0, json.dumps({"accepted": True, "event_id": "e" * 64})
        return 0, "{}"

    tracker = agy_acp.ProgressTracker(
        buzz_runner=fake_buzz,
        clock=lambda: now[0],
        enabled=True,
        tick_interval=60.0,
    )
    params = {
        "prompt": [
            {
                "type": "text",
                "text": 'Tags: [["h","d5a99dd3-87ec-52a7-a16e-76e2e6b17bce"]]\n'
                f"Event ID: {'a' * 64}\n",
            }
        ]
    }
    try:
        tracker.start_turn(1, params)
        titles = [
            "terminal: cd /work && /work/bin/beacon-intel news --ticker GOOGL",
            "read: /work/.googl.json",
        ] + [
            f"terminal: cd /work && /work/bin/beacon-intel news --hours {h}"
            for h in (1, 2, 3, 4, 5)
        ]
        for n, title in enumerate(titles):
            tracker.on_update(
                {"sessionUpdate": "tool_call", "toolCallId": f"t{n}", "title": title}
            )
            tracker.on_update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": f"t{n}",
                    "status": "failed" if n == 1 else "completed",
                }
            )
        now[0] += 36.0
        tracker.sync()
        tracker.finish_turn(1, ok=True)
        tracker.sync()
        final = calls[-1][0][6]
        lines = final.splitlines()
        assert lines[0] == "✅ **Work log** *(completed in 36s)* · 7 steps"
        assert lines[1] == "- *+1 earlier*"
        assert lines[2] == "- ⚠️ Read `.googl.json`"
        assert lines[3] == "- Ran `beacon-intel news --hours 1`"
        assert "•" not in final and "cd /work" not in final and "/work/bin" not in final
    finally:
        tracker.close()


def test_agent_notes_never_suggest_editing_with_stdin():
    """`buzz messages edit` has no stdin form: an agent following "--content -"
    wiped its own answer to a literal "-" (Happy Valley Beacon, 2026-12-30)."""
    from team_builder import agy_acp, worker

    for note in (worker.LONG_TASK_PROGRESS_NOTE, agy_acp.NON_INTERACTIVE_NOTE):
        assert "edit --event <id> --content -" not in note
        assert '--content "$(cat /work/.buzz-reply.md)"' in note
