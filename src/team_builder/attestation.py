"""Direct human-owner NIP-OA attestation and pre-attested worker pool."""

import getpass
import hashlib
import hmac
import json
import re
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

from .buzz import Buzz, policy
from .nostr import attestation, key, parse_key, public, verify_attestation
from .storage import private_write

SLUG = re.compile(r"^[a-z][a-z0-9-]{0,47}$")
POOL_FILE = "attested_pool.json"
DEFAULT_POOL_SIZE = 16
MAX_POOL_SIZE = 64


def read_pool(root):
    path = Path(root) / POOL_FILE
    if not path.is_file():
        return []
    try:
        items = json.loads(path.read_text())
        return items if isinstance(items, list) else []
    except (OSError, ValueError):
        return []


def write_pool(root, entries):
    private_write(Path(root) / POOL_FILE, list(entries))


def pop_pool_slot(root):
    pool = read_pool(root)
    if not pool:
        return None
    slot = pool.pop(0)
    write_pool(root, pool)
    return slot


def operator_token(secrets):
    return hmac.new(
        secrets["admin"].encode(),
        b"team-builder-local-agent-attest-v1",
        hashlib.sha256,
    ).hexdigest()


def is_owner_attested(config, agent):
    owner = config.get("owner")
    tag = agent.get("auth_tag")
    return bool(
        owner
        and isinstance(tag, list)
        and len(tag) == 4
        and tag[0] == "auth"
        and tag[1] == owner
    )


def mint_pool(owner_client, owner_secret, count=DEFAULT_POOL_SIZE):
    """Pre-mint owner-attested worker identities while owner_secret is in memory."""
    if type(count) is not int or not 0 <= count <= MAX_POOL_SIZE:
        raise ValueError(f"Pool count must be between 0 and {MAX_POOL_SIZE}")
    if count == 0:
        return []
    entries = []
    default_policy = policy("Agent")
    for _ in range(count):
        agent_secret = key()
        agent_pubkey = public(agent_secret)
        event = owner_client.event(30177, [["d", agent_pubkey]], default_policy)
        entries.append(
            {
                "secret": agent_secret,
                "pubkey": agent_pubkey,
                "auth_tag": attestation(owner_secret, agent_pubkey),
                "_event_id": event["id"],
            }
        )
    last = entries[-1]
    observed = owner_client.head(30177, owner_client.pubkey, last["pubkey"])
    if not observed or observed["id"] != last["_event_id"]:
        raise RuntimeError("Pre-attested agent policy failed authoritative readback")
    return [
        {k: v for k, v in item.items() if k in ("secret", "pubkey", "auth_tag")}
        for item in entries
    ]


def configure(manager, agent_id, auth_tag):
    if not isinstance(agent_id, str) or not SLUG.fullmatch(agent_id):
        raise ValueError("Invalid agent ID")
    agent = manager.resource(agent_id, "agent")
    if agent["state"] == "archived":
        raise ValueError("Cannot attest an archived agent")
    owner = manager.config["owner"]
    if not verify_attestation(auth_tag, agent["pubkey"], expected_owner=owner):
        raise ValueError("Invalid owner NIP-OA attestation for this agent")
    registration = manager.buzz.head(30177, owner, agent["pubkey"])
    if not registration:
        raise ValueError(
            "Owner kind:30177 agent registration not found on relay; retry attestation"
        )
    if agent.get("auth_tag") != list(auth_tag):
        agent.pop("owner_materialized", None)
    agent["auth_tag"] = list(auth_tag)
    manager.save_agent(agent)
    manager.register_agent(agent)
    from .runtime import python_for, write_agent_files

    write_agent_files(manager.root, manager.config, manager.secrets, agent)
    if agent["state"] == "running":
        name = manager.name(agent)
        if manager.docker.inspect(name):
            manager.docker.restart(name, python_for(agent))
        else:
            manager.launch(agent)
    return {
        "agent": agent["id"],
        "pubkey": agent["pubkey"],
        "owner": owner,
        "relay_observer": True,
        "state": agent["state"],
    }


def store_pool(manager, entries):
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_POOL_SIZE:
        raise ValueError(f"Pool entries must be a list of 1..{MAX_POOL_SIZE} items")
    owner = manager.config["owner"]
    existing = read_pool(manager.root)
    seen = {a["pubkey"] for a in manager.registry.list("agent")} | {
        item["pubkey"]
        for item in existing
        if isinstance(item, dict) and "pubkey" in item
    }
    validated = []
    for item in entries:
        if not isinstance(item, dict) or set(item) != {"secret", "pubkey", "auth_tag"}:
            raise ValueError("Invalid pre-attested pool entry")
        secret = parse_key(item["secret"])
        pubkey = public(secret)
        if pubkey != item["pubkey"] or pubkey in seen:
            raise ValueError("Invalid or duplicate pre-attested pool pubkey")
        if not verify_attestation(item["auth_tag"], pubkey, expected_owner=owner):
            raise ValueError("Invalid owner NIP-OA attestation in pool entry")
        if not manager.buzz.head(30177, owner, pubkey):
            raise ValueError(
                "Owner kind:30177 registration not found on relay for pooled identity"
            )
        seen.add(pubkey)
        validated.append(
            {
                "secret": secret,
                "pubkey": pubkey,
                "auth_tag": list(item["auth_tag"]),
            }
        )
    room = max(0, MAX_POOL_SIZE - len(existing))
    added = validated[:room]
    updated = existing + added
    write_pool(manager.root, updated)
    return {
        "pooled": len(added),
        "attested_pool_available": len(updated),
        "owner": owner,
    }


def operator_apply(manager, request_id, agent=None, auth_tag=None, pool=None):
    identifier = "operator-attest/" + str(uuid.UUID(request_id))
    if pool is not None:
        if agent is not None or auth_tag is not None:
            raise ValueError("Cannot combine agent and pool in one request")
        if not isinstance(pool, list) or not 1 <= len(pool) <= MAX_POOL_SIZE:
            raise ValueError("Invalid pool size")
        pubkeys = [
            item.get("pubkey") if isinstance(item, dict) else None for item in pool
        ]
        if any(not isinstance(pk, str) or len(pk) != 64 for pk in pubkeys):
            raise ValueError("Invalid pool entry pubkey")
        # Never persist secret keys in the registry operations audit table.
        op = {
            "action": "attest_pool",
            "pubkeys": pubkeys,
            "owner": manager.config["owner"],
        }
    else:
        if agent is None or auth_tag is None:
            raise ValueError("Supply agent and auth_tag, or pool")
        op = {
            "action": "attest_agent",
            "agent": agent,
            "owner": manager.config["owner"],
        }
    manager.registry.bind(identifier, [op])
    previous = manager.registry.operation(identifier, op)
    if previous["state"] == "complete":
        return json.loads(previous["result"])
    try:
        result = (
            store_pool(manager, pool)
            if pool is not None
            else configure(manager, agent, auth_tag)
        )
    except Exception:
        manager.registry.outcome(
            identifier,
            "failed",
            {"error": "Agent owner attestation failed; retry"},
        )
        raise
    manager.registry.outcome(identifier, "complete", result)
    return result


def _load_agents(root, agent_id=None, all_agents=False):
    db_path = root / "registry.sqlite3"
    if not db_path.is_file():
        raise ValueError(f"Registry not found at {db_path}")
    with sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=5) as db:
        if all_agents:
            rows = db.execute(
                "SELECT body FROM resources WHERE kind='agent' ORDER BY id"
            ).fetchall()
            items = [json.loads(r[0]) for r in rows]
            return [a for a in items if a.get("state") != "archived"]
        row = db.execute(
            "SELECT body FROM resources WHERE id=?", ("agent/" + agent_id,)
        ).fetchone()
    if not row:
        raise ValueError(f"Unknown agent: {agent_id}")
    agent = json.loads(row[0])
    if agent.get("state") == "archived":
        raise ValueError(f"Agent {agent_id!r} is archived")
    return [agent]


def _current_pool_count(root):
    return len(read_pool(root))


def _default_apply(root, payload):
    script = """import json,sys,httpx
from pathlib import Path
from team_builder.attestation import operator_token
secrets=json.loads(Path('/state/secrets.json').read_text())
with httpx.Client(trust_env=False,timeout=300) as client:
    result=client.post('http://127.0.0.1:8088/operator/attest-agent',headers={'Authorization':'Bearer '+operator_token(secrets)},json=json.load(sys.stdin))
    if result.status_code != 200:
        try:
            detail = result.json().get('error') or 'HTTP ' + str(result.status_code)
        except ValueError:
            detail = 'HTTP ' + str(result.status_code)
        raise SystemExit('Agent attestation failed: ' + detail)
    print(json.dumps(result.json()))
"""
    proc = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(root / "compose.yaml"),
            "exec",
            "-T",
            "manager",
            "/opt/hermes/.venv/bin/python",
            "-c",
            script,
        ],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
        timeout=320,
    )
    if proc.returncode:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
        raise RuntimeError(detail)
    return json.loads(proc.stdout.strip())


def attest_command(
    state_dir,
    agent_id=None,
    *,
    all_agents=False,
    pool=None,
    owner_key_file=None,
    request_id=None,
    non_interactive=False,
    buzz_factory=Buzz,
    apply_fn=None,
    out=print,
):
    if agent_id and all_agents:
        raise ValueError("Cannot combine an agent ID with --all")
    if not agent_id and not all_agents and pool is None:
        raise ValueError(
            "Supply an agent ID (e.g. team-builder agent attest dragon), --all, or --pool COUNT"
        )
    if pool is not None and (type(pool) is not int or not 0 <= pool <= MAX_POOL_SIZE):
        raise ValueError(f"--pool must be between 0 and {MAX_POOL_SIZE}")
    if request_id and (all_agents or (agent_id and pool)):
        raise ValueError(
            "--request-id can only be used for a single agent or standalone --pool request"
        )
    root = Path(state_dir).expanduser().resolve()
    config_path = root / "config.json"
    if not config_path.is_file():
        raise ValueError(f"No Team Builder installation at {root}")
    config = json.loads(config_path.read_text())
    targets = (
        _load_agents(root, agent_id=agent_id, all_agents=all_agents)
        if (agent_id or all_agents)
        else []
    )
    if all_agents and pool is None:
        pool_to_mint = max(0, DEFAULT_POOL_SIZE - _current_pool_count(root))
    else:
        pool_to_mint = pool or 0
    if not targets and pool_to_mint == 0:
        out("All agents and pre-attested identity pool are already up to date.")
        return []

    from .cli import secret_file

    raw_key = secret_file(owner_key_file, "Owner key")
    if not raw_key:
        if non_interactive or not sys.stdin.isatty():
            raise ValueError(
                "Supply --owner-key-file when running team-builder agent attest non-interactively"
            )
        raw_key = getpass.getpass(
            "Owner Nostr private key (nsec or 64-char hex): "
        ).strip()
    owner_secret = parse_key(raw_key)
    raw_key = None
    if public(owner_secret) != config["owner"]:
        owner_secret = None
        raise ValueError("Owner key does not match this installation")

    bind = config.get("bind", "127.0.0.1")
    host = "127.0.0.1" if bind in ("0.0.0.0", "", None) else bind
    origin = (
        f"http://{host}:{config['port']}"
        if config.get("port")
        else config["advertised_url"].rstrip("/")
    )
    signed = []
    minted_pool = []
    owner_client = buzz_factory(
        origin,
        owner_secret,
        config["relay"],
        canonical_origin=config["advertised_url"],
    )
    try:
        for agent in targets:
            owner_client.replace(
                30177,
                [["d", agent["pubkey"]]],
                policy(agent["name"]),
            )
            signed.append((agent["id"], attestation(owner_secret, agent["pubkey"])))
        if pool_to_mint > 0:
            minted_pool = mint_pool(owner_client, owner_secret, pool_to_mint)
    finally:
        del owner_client
        owner_secret = None

    submit = apply_fn or (lambda payload: _default_apply(root, payload))
    results = []
    for target_id, tag in signed:
        req = str(uuid.UUID(request_id)) if request_id else str(uuid.uuid4())
        result = submit({"agent": target_id, "auth_tag": tag, "request_id": req})
        results.append(result)
        out(
            f"Attested {result['agent']} ({result['pubkey'][:12]}…) to owner "
            f"{result['owner'][:12]}…; native relay-observer streaming enabled."
        )
    if minted_pool:
        req = (
            str(uuid.UUID(request_id))
            if (request_id and not signed)
            else str(uuid.uuid4())
        )
        pool_result = submit({"pool": minted_pool, "request_id": req})
        results.append(pool_result)
        out(
            f"Pre-attested {pool_result['pooled']} future agent slot(s) "
            f"({pool_result['attested_pool_available']} available in pool)."
        )
    return results
