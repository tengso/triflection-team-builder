import io
import json
import shutil
import sys

import pytest
from conftest import message

from team_builder import agy_acp, harness_config
from team_builder.agent_config import add_catalog, configure, inspect_config
from team_builder.credentials import store_credential
from team_builder.dm_policy import approved_relay, dm_environment, grant
from team_builder.harness_config import Agy
from team_builder.runtime import AGY_DEFAULT_MODEL, HARNESSES
from team_builder.storage import private_write


def test_agy_config_mcp_skills_and_settings_preservation(tmp_path):
    home = tmp_path / "home"
    managed = tmp_path / "managed"
    state = tmp_path / "state"
    # Pre-existing Google account metadata in settings.json must survive reloads,
    # while stale API-key mode ("modelProvider": "gemini") is cleared for OAuth.
    private_write(
        home / ".gemini/antigravity-cli/settings.json",
        {
            "colorScheme": "dark",
            "modelProvider": "gemini",
            "toolPermission": "strict",
        },
    )
    large_soul = "Role: " + ("x" * 30000)
    private_write(state / "SOUL.md", large_soul.encode())
    private_write(
        managed / "harness.json",
        {
            "harness": "agy",
            "agent_id": "ada",
            "agent_name": "Ada",
            "model": AGY_DEFAULT_MODEL,
            "provider": "openrouter",
            "base_url": None,
            "key_env": "OPENROUTER_API_KEY",
            "relay_url": "http://relay:3000",
            "channels": ["c1"],
            "owner": "o" * 64,
            "mcp_servers": {
                "deployments": {
                    "command": "/opt/team-builder/.venv/bin/python",
                    "args": ["/run/team/deployment_mcp.py"],
                    "env": {"DEPLOYMENT_AGENT": "ada", "DEPLOYMENT_TOKEN": "tok"},
                },
                "assigned-search": {
                    "url": "https://mcp.example.com/mcp",
                    "headers": {"Authorization": "Bearer mcp-secret"},
                    "tools": {"include": ["web_search", "fetch_doc"]},
                },
                "assigned-empty": {
                    "url": "https://empty.example.com/mcp",
                    "tools": {"include": []},
                },
            },
        },
    )
    private_write(
        managed / "skills.json",
        {"runbook": "---\nname: team-managed-runbook\ndescription: Runbook\n---\nBody"},
    )
    env = {"HOME": str(home)}
    harness_config.prepare(managed, env, state)

    settings_path = home / Agy.config_path
    assert settings_path.stat().st_mode & 0o777 == 0o600
    settings = json.loads(settings_path.read_text())
    assert settings == {"colorScheme": "dark", "toolPermission": "always-proceed"}

    auth_path = home / ".gemini/antigravity-cli/cache/acp-auth-state.json"
    assert auth_path.stat().st_mode & 0o777 == 0o600
    assert json.loads(auth_path.read_text()) == {"methodId": "oauth-personal"}

    mcp_path = home / ".gemini/config/mcp_config.json"
    assert mcp_path.stat().st_mode & 0o777 == 0o600
    mcp_doc = json.loads(mcp_path.read_text())["mcpServers"]
    assert mcp_doc["deployments"] == {
        "command": "/opt/team-builder/.venv/bin/python",
        "args": ["/run/team/deployment_mcp.py"],
        "env": {"DEPLOYMENT_AGENT": "ada", "DEPLOYMENT_TOKEN": "tok"},
    }
    assert mcp_doc["assigned-search"] == {
        "url": "https://mcp.example.com/mcp",
        "headers": {"Authorization": "Bearer mcp-secret"},
        "enabledTools": ["web_search", "fetch_doc"],
    }
    assert mcp_doc["assigned-empty"] == {
        "url": "https://empty.example.com/mcp",
        "disabled": True,
    }
    assert (home / ".gemini/config/skills/team-managed-runbook/SKILL.md").is_file()

    # Revoking MCP and skills clears mcp_config.json and managed skill files.
    private_write(
        managed / "harness.json",
        {
            **json.loads((managed / "harness.json").read_text()),
            "mcp_servers": {},
        },
    )
    private_write(managed / "skills.json", {})
    harness_config.prepare(managed, env, state)
    assert json.loads(mcp_path.read_text()) == {"mcpServers": {}}
    assert not (home / ".gemini/config/skills/team-managed-runbook/SKILL.md").exists()


def test_agy_runtime_isolation_default_model_and_deployments(manager, monkeypatch):
    monkeypatch.setattr("os.chown", lambda *args: None)
    monkeypatch.setattr(manager, "launch", manager.__class__.launch.__get__(manager))
    manager.config["images"] = {"agy": "team-builder-agy:local"}
    store_credential(manager.root, "mcp-cred", "mcp-bearer-secret")
    add_catalog(
        manager,
        {
            "id": "docs",
            "kind": "mcp",
            "name": "Docs",
            "url": "https://docs.example.com/mcp",
            "credential": "mcp-cred",
            "tools": ["lookup"],
        },
    )
    ops = [
        {"action": "create_channel", "id": "dev", "name": "Development"},
        {
            "action": "create_agent",
            "id": "ada",
            "name": "Ada",
            "instructions": "Build and deploy services",
            "channels": ["dev"],
            "harness": "agy",
        },
    ]
    assert manager.execute(message(manager, "agy-1"), ops)["state"] == "complete"
    agent = manager.resource("ada", "agent")
    spec = manager.docker.specs[manager.name(agent)]
    assert spec["Image"] == "team-builder-agy:local"
    assert HARNESSES["agy"]["acp"] == [
        "/opt/team-builder/.venv/bin/team-builder-worker",
        "agy-acp",
    ]
    for expected_env in (
        "TEAM_BUILDER_HARNESS=agy",
        "AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1",
        "AGY_CLI_DISABLE_AUTO_UPDATE=1",
    ):
        assert expected_env in spec["Env"]

    managed = manager.root / "agents/ada/managed"
    env = json.loads((managed / "env.json").read_text())
    assert "OPENROUTER_API_KEY" not in env and "OPENAI_API_KEY" not in env
    assert env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] == "1"
    assert env["AGY_CLI_DISABLE_AUTO_UPDATE"] == "1"
    harness_doc = json.loads((managed / "harness.json").read_text())
    assert harness_doc["model"] == AGY_DEFAULT_MODEL == "gemini-4-neon-high"

    # Mission Control and inspect_agent_configuration resolve gemini-4-neon-high.
    info = inspect_config(manager, "ada")
    assert info["settings"]["model"] == "gemini-4-neon-high"
    from unittest.mock import Mock

    from team_builder.dashboard_observe import Observer

    engine = Mock(sample=lambda _: {"status": "running", "health": "healthy"})
    observed = Observer(manager, engine=engine, buzz=manager.buzz).resource(
        "agent", agent
    )[1]
    assert observed["model"] == "gemini-4-neon-high"
    assert observed["harness"] == "agy"

    # Scoped team-owner DM policy works before release-agent elevation, never community-wide.
    dm_cfg = {"relay": manager.config["relay"], "owner": manager.config["owner"]}
    assert grant(dm_cfg, agent) is None
    team_grant = grant(dm_cfg, agent, "team-owner")
    assert team_grant and team_grant["harness"] == "agy"
    private_write(manager.root / "community-dms.json", {"ada": team_grant})
    assert dm_environment(manager.root, dm_cfg, agent) == {
        "BUZZ_ACP_TEAM_OWNER_DM": f"{dm_cfg['relay']}:{dm_cfg['owner']}"
    }
    assert not approved_relay(manager.root, dm_cfg, agent)

    # Catalog MCP assignment and custom model selection work via configure_agent.
    updated = {
        **info["settings"],
        "model": "gemini-4-carbon-high",
        "mcp": ["docs"],
    }
    assert configure(manager, "ada", 0, updated)["status"] == "starting"
    harness_doc = json.loads((managed / "harness.json").read_text())
    assert harness_doc["model"] == "gemini-4-carbon-high"
    assert harness_doc["mcp_servers"]["assigned-docs"] == {
        "url": "https://docs.example.com/mcp",
        "tools": {"include": ["lookup"]},
        "headers": {"Authorization": "Bearer mcp-bearer-secret"},
    }

    # Release-agent role provisions deployment_mcp.py, rules.toml, and runbook skill,
    # and automatically revokes team-owner DM eligibility.
    from team_builder.release_changes import release_agent

    assert release_agent(manager.deployments, "ada", True)["release_agent"] is True
    assert (managed / "deployment_mcp.py").is_file()
    assert (managed / "rules.toml").is_file()
    harness_doc = json.loads((managed / "harness.json").read_text())
    assert harness_doc["mcp_servers"]["deployments"]["args"] == [
        "/run/team/deployment_mcp.py"
    ]
    skills = json.loads((managed / "skills.json").read_text())
    assert "team-release-runbook" in skills
    assert not dm_environment(manager.root, dm_cfg, manager.resource("ada", "agent"))


def test_agy_acp_bridge_sets_model_and_injects_system_prompt(tmp_path):
    mock_server = tmp_path / "mock_agy.py"
    log_file = tmp_path / "received.jsonl"
    mock_server.write_text(
        f"""import json, sys
log = open({str(log_file)!r}, "w")
for line in sys.stdin:
    log.write(line)
    log.flush()
    msg = json.loads(line)
    method = msg.get("method")
    if method == "initialize":
        resp = {{"jsonrpc": "2.0", "id": msg["id"], "result": {{"protocolVersion": 1}}}}
    elif method == "session/new":
        cwd = msg["params"]["cwd"]
        if cwd == "/unauth":
            resp = {{"jsonrpc": "2.0", "id": msg["id"], "error": {{"code": -32000, "message": "Authentication required"}}}}
        else:
            print(json.dumps({{"jsonrpc": "2.0", "method": "session/update", "params": {{"note": "boot"}}}}), flush=True)
            resp = {{"jsonrpc": "2.0", "id": msg["id"], "result": {{"sessionId": "s-1", "models": {{"currentModelId": "gemini-4-neon-high"}}}}}}
    elif method == "session/set_model":
        model_id = msg["params"]["modelId"]
        if model_id == "unavailable-model":
            resp = {{"jsonrpc": "2.0", "id": msg["id"], "error": {{"code": -32602, "message": "Model unavailable on plan"}}}}
        else:
            resp = {{"jsonrpc": "2.0", "id": msg["id"], "result": {{}}}}
    else:
        resp = {{"jsonrpc": "2.0", "id": msg["id"], "result": {{"echo": method}}}}
    print(json.dumps(resp), flush=True)
"""
    )
    managed = tmp_path / "managed"
    state = tmp_path / "state"
    soul = "Agent SOUL instructions " + ("A" * 26000)
    private_write(state / "SOUL.md", soul.encode())

    # 1. Custom model triggers session/set_model and updates currentModelId; >24KB SOUL is preserved intact.
    private_write(managed / "harness.json", {"model": "gemini-4-carbon-high"})
    requests = "\n".join(
        json.dumps(m)
        for m in [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "session/new",
                "params": {"cwd": "/work"},
            },
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/new",
                "params": {"cwd": "/unauth"},
            },
        ]
    )
    out = io.StringIO()
    rc = agy_acp.serve(
        [sys.executable, str(mock_server)],
        managed=managed,
        state=state,
        stdin=io.StringIO(requests + "\n"),
        stdout=out,
    )
    assert rc == 0
    responses = [json.loads(line) for line in out.getvalue().splitlines()]
    assert any(r.get("method") == "session/update" for r in responses)
    by_id = {r["id"]: r for r in responses if "id" in r}
    assert set(by_id) == {1, 2, 3}
    assert by_id[2]["result"]["models"]["currentModelId"] == "gemini-4-carbon-high"
    assert by_id[3]["error"]["code"] == -32000

    received = [json.loads(line) for line in log_file.read_text().splitlines()]
    assert sorted(r["method"] for r in received) == [
        "initialize",
        "session/new",
        "session/new",
        "session/set_model",
    ]
    set_model = next(r for r in received if r["method"] == "session/set_model")
    assert set_model["params"] == {
        "sessionId": "s-1",
        "modelId": "gemini-4-carbon-high",
    }
    appended = received[1]["params"]["_meta"]["antigravity"]["systemPrompt"]["append"]
    assert appended.startswith(soul)
    assert "buzz messages send" in appended

    # 2. Matching default model skips session/set_model; unavailable model propagates error.
    private_write(managed / "harness.json", {"model": "gemini-4-neon-high"})
    out2 = io.StringIO()
    agy_acp.serve(
        [sys.executable, str(mock_server)],
        managed=managed,
        state=state,
        stdin=io.StringIO(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "session/new",
                    "params": {"cwd": "/work"},
                }
            )
            + "\n"
        ),
        stdout=out2,
    )
    received2 = [json.loads(line) for line in log_file.read_text().splitlines()]
    assert [r["method"] for r in received2] == ["session/new"]

    private_write(managed / "harness.json", {"model": "unavailable-model"})
    out3 = io.StringIO()
    agy_acp.serve(
        [sys.executable, str(mock_server)],
        managed=managed,
        state=state,
        stdin=io.StringIO(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "session/new",
                    "params": {"cwd": "/work"},
                }
            )
            + "\n"
        ),
        stdout=out3,
    )
    err_msgs = [
        json.loads(line)
        for line in out3.getvalue().splitlines()
        if json.loads(line).get("id") == 11
    ]
    assert err_msgs[0]["error"]["message"] == "Model unavailable on plan"


def test_agy_login_forwards_proxy_and_restarts_gateway(tmp_path, monkeypatch):
    managed = tmp_path / "managed"
    private_write(
        managed / "env.json",
        {
            "HTTPS_PROXY": "http://proxy.internal:3128",
            "BUZZ_PRIVATE_KEY": "do-not-expose",
        },
    )
    captured = {}
    restarted = []

    class Result:
        returncode = 0

    def fake_run(cmd, env, check):
        captured["cmd"] = cmd
        captured["env"] = env
        return Result()

    monkeypatch.setattr(agy_acp.subprocess, "run", fake_run)
    monkeypatch.setattr(
        "team_builder.worker_supervisor.request_restart",
        lambda: restarted.append(True),
    )
    assert agy_acp.login(managed=managed) == 0
    assert captured["cmd"] == ["agy", "login", "--no-browser"]
    assert captured["env"]["HTTPS_PROXY"] == "http://proxy.internal:3128"
    assert captured["env"]["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] == "1"
    assert captured["env"]["AGY_CLI_DISABLE_AUTO_UPDATE"] == "1"
    assert "BUZZ_PRIVATE_KEY" not in captured["env"]
    assert restarted == [True]


@pytest.mark.skipif(not shutil.which("agy"), reason="agy binary not installed locally")
def test_live_agy_binary_offline_acp_handshake(tmp_path, monkeypatch):
    home = tmp_path / "home"
    work = tmp_path / "work"
    managed = tmp_path / "managed"
    state = tmp_path / "state"
    work.mkdir()
    private_write(
        managed / "harness.json", {"harness": "agy", "model": AGY_DEFAULT_MODEL}
    )
    private_write(state / "SOUL.md", b"You are Ada.")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("AGY_CLI_FORCE_FILE_TOKEN_STORAGE", "1")
    monkeypatch.setenv("AGY_CLI_DISABLE_AUTO_UPDATE", "1")
    harness_config.prepare(managed, {"HOME": str(home)}, state)

    requests = "\n".join(
        [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": 1, "clientCapabilities": {}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "session/new",
                    "params": {"cwd": str(work), "mcpServers": []},
                }
            ),
        ]
    )
    out = io.StringIO()
    assert (
        agy_acp.serve(
            managed=managed,
            state=state,
            stdin=io.StringIO(requests + "\n"),
            stdout=out,
        )
        == 0
    )
    replies = {
        msg["id"]: msg
        for line in out.getvalue().splitlines()
        if "id" in (msg := json.loads(line))
    }
    assert replies[1]["result"]["protocolVersion"] == 1
    assert replies[2]["error"]["code"] == -32000


def test_agy_packaging_pins_and_local_only_distribution(tmp_path):
    import runpy
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    sources = json.loads((repo / "packaging/sources.json").read_text())
    assert sources["agy"]["version"] == "1.6.4"
    assert sources["agy"]["url"].startswith("https://storage.googleapis.com/")
    assert len(sources["agy"]["sha512"]) == 128

    # Public images.json and publish-images.yml remain local-only for agy.
    published = json.loads(
        (repo / "src/team_builder/resources/images.json").read_text()
    )
    assert "agy" not in published

    helper = runpy.run_path(str(repo / "packaging/prepare_images.py"))
    helper["prepare_harness"](repo, sources, tmp_path)
    pinned = json.loads((tmp_path / "harness/harness.json").read_text())
    assert pinned["agy"] == sources["agy"]
    install_script = (tmp_path / "harness/install_harness.sh").read_text()
    assert "sha512sum -c -" in install_script and "agy acp --help" in install_script
