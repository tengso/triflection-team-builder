"""Run inside the local agy candidate image without network, secrets or model calls."""

import io
import json
import os
from pathlib import Path

from team_builder import agy_acp
from team_builder.harness_config import Agy
from team_builder.runtime import AGY_DEFAULT_MODEL
from team_builder.storage import private_write

assert os.getuid() == 10000
home = Path.home()
managed = home / ".smoke-managed"
state = home / ".team-builder"
Agy().write_config(
    {
        "model": AGY_DEFAULT_MODEL,
        "mcp_servers": {
            "deployments": {
                "command": "/opt/team-builder/.venv/bin/python",
                "args": ["/run/team/deployment_mcp.py"],
                "env": {"DEPLOYMENT_AGENT": "smoke", "DEPLOYMENT_TOKEN": "synthetic"},
            }
        },
    },
    home,
)
private_write(managed / "harness.json", {"harness": "agy", "model": AGY_DEFAULT_MODEL})
private_write(state / "SOUL.md", b"Smoke test agent.")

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
                "params": {"cwd": "/work", "mcpServers": []},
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
print("PASS: Antigravity ACP initialization, OAuth gate and shutdown")
