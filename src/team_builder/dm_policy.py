"""Operator-managed grants, separate from agent-editable settings."""

import argparse
import fcntl
import json
import re
import sqlite3
from pathlib import Path

from .storage import private_write


def grant(config, agent, mode="community"):
    from .runtime import harness_of, release_agent

    if agent["id"] == "coa" or release_agent(agent):
        return None
    keys = {"relay": config.get("relay"), "pubkey": agent.get("pubkey")}
    harness = harness_of(agent)
    if mode == "team-owner" and harness in ("hermes", "opencode", "agy"):
        keys["owner"] = config.get("owner")
        if keys["owner"] in (keys["relay"], keys["pubkey"]):
            return None
    elif mode != "community" or harness != "hermes":
        return None
    if all(
        isinstance(k, str) and re.fullmatch("[0-9a-f]{64}", k) for k in keys.values()
    ):
        if mode == "team-owner":
            return {**keys, "mode": mode, "harness": harness}
        return keys  # Preserve existing operator-approved Hermes grants.
    return None


def dm_environment(root, config, agent):
    try:
        policy = json.loads((root / "community-dms.json").read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(policy, dict):
        return {}
    entry = policy.get(agent["id"])
    if not isinstance(entry, dict):
        return {}
    if entry == grant(config, agent, "team-owner"):
        return {"BUZZ_ACP_TEAM_OWNER_DM": f"{entry['relay']}:{entry['owner']}"}
    if entry == grant(config, agent):
        return {"BUZZ_ACP_COMMUNITY_DM_RELAY": entry["relay"]}
    return {}


def approved_relay(root, config, agent):
    return dm_environment(root, config, agent).get("BUZZ_ACP_COMMUNITY_DM_RELAY", "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path)
    parser.add_argument(
        "action", choices=["enable", "disable", "owner-only", "team-owner", "community"]
    )
    parser.add_argument("agent")
    args = parser.parse_args()
    root = args.state.resolve()
    with (root / "init.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        config = json.loads((root / "config.json").read_text())
        if config["host_root"] != str(root):
            parser.error("Not the recorded installation path")
        path = root / "community-dms.json"
        policy = json.loads(path.read_text()) if path.exists() else {}
        if args.action in ("disable", "owner-only"):
            policy.pop(args.agent, None)
        else:
            db = sqlite3.connect(
                (root / "registry.sqlite3").as_uri() + "?mode=ro", uri=True
            )
            try:
                row = db.execute(
                    "SELECT body FROM resources WHERE id=?", ("agent/" + args.agent,)
                ).fetchone()
            finally:
                db.close()
            agent = json.loads(row[0]) if row else None
            mode = "community" if args.action == "enable" else args.action
            entry = grant(config, agent, mode) if agent else None
            if not entry or agent["id"] != args.agent:
                parser.error("Unknown or ineligible agent")
            policy[args.agent] = entry
        private_write(path, policy)
    print("Policy saved. Restart the manager and verify workers to apply.")


if __name__ == "__main__":
    main()
