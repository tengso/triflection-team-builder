"""Run inside the candidate image without network, user secrets or model calls."""

import json
import os
import subprocess
from pathlib import Path

from team_builder.harness_config import OpenCode

assert os.getuid() == 10000
assert Path("/etc/opencode/opencode.json").is_file()
OpenCode().write_config(
    {
        "model": "synthetic/test",
        "provider": "custom",
        "key_env": "PROOF_KEY",
        "base_url": "http://127.0.0.1:8100/v1",
    },
    Path.home(),
)
os.environ["PROOF_KEY"] = "synthetic-only"
proc = subprocess.Popen(
    ["opencode", "acp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
)


def request(i, method, params):
    print(
        json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}),
        file=proc.stdin,
        flush=True,
    )
    for line in proc.stdout:
        response = json.loads(line)
        if response.get("id") == i:
            return response["result"]
    raise RuntimeError("OpenCode exited before responding")


assert (
    request(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})[
        "protocolVersion"
    ]
    == 1
)
assert request(2, "session/new", {"cwd": "/work", "mcpServers": []})["sessionId"]
proc.stdin.close()
assert proc.wait(timeout=20) == 0
print("PASS: OpenCode ACP initialization, session and shutdown")
