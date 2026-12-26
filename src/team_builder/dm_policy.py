"""Operator-managed grants, separate from agent-editable settings."""

import argparse
import fcntl
import json
import re
import sqlite3
from pathlib import Path

from .storage import private_write


def grant(config, agent):
    from .runtime import harness_of, release_agent

    if agent["id"] == "coa" or release_agent(agent) or harness_of(agent) != "hermes":
        return None
    keys = {"relay": config.get("relay"), "pubkey": agent.get("pubkey")}
    if all(
        isinstance(k, str) and re.fullmatch("[0-9a-f]{64}", k) for k in keys.values()
    ):
        return keys
    return None


def approved_relay(root, config, agent):
    expected = grant(config, agent)
    if expected:
        try:
            policy = json.loads((root / "community-dms.json").read_text())
        except (OSError, ValueError):
            return ""
        if isinstance(policy, dict) and policy.get(agent["id"]) == expected:
            return expected["relay"]
    return ""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path)
    parser.add_argument("action", choices=["enable", "disable"])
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
        if args.action == "disable":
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
            entry = grant(config, agent) if agent else None
            if not entry or agent["id"] != args.agent:
                parser.error("Unknown or ineligible agent")
            policy[args.agent] = entry
        private_write(path, policy)
    print("Policy saved. Restart the manager and verify workers to apply.")


if __name__ == "__main__":
    main()
