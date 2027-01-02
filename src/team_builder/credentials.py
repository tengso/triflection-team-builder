"""Immutable named credentials; approval records contain only their names."""

import hashlib
import hmac
import json
import re
import uuid

from .storage import private_write


def store_credential(root, identifier, api_key):
    if not isinstance(identifier, str) or not re.fullmatch(
        r"[a-z][a-z0-9-]{0,47}", identifier
    ):
        raise ValueError("Credential ID must be a lowercase slug")
    if not isinstance(api_key, str) or not api_key.strip() or len(api_key) > 16384:
        raise ValueError("Invalid credential")
    path = root / "credentials" / (identifier + ".json")
    if path.is_symlink():
        raise ValueError("Credential path must not be a symbolic link")
    if path.exists():
        if json.loads(path.read_text())["api_key"] != api_key:
            raise ValueError("Credential ID already exists; use a new ID for rotation")
        return
    private_write(path, {"api_key": api_key})


def check_harness_credential(root, harness, identifier):
    if harness != "grok":
        return
    key = json.loads((root / "credentials" / (identifier + ".json")).read_text())[
        "api_key"
    ]
    if not key.startswith("xai-"):
        raise ValueError(
            "grok agents need an xAI API key (xai-...); store it with team-builder credential"
        )


def assign_harness_credential(manager, op):
    from .models import CREDENTIAL_HARNESSES, OPTIONAL_CREDENTIAL_HARNESSES
    from .runtime import harness_of

    agent = manager.resource(op["agent"], "agent")
    if agent["state"] in ("archived", "archiving"):
        raise ValueError("Archived agents cannot change credentials")
    harness = harness_of(agent)
    if harness not in CREDENTIAL_HARNESSES + OPTIONAL_CREDENTIAL_HARNESSES:
        raise ValueError("Only devin, auggie and grok agents use a harness credential")
    path = manager.root / "credentials" / (op["credential"] + ".json")
    if not path.is_file() or path.is_symlink():
        raise ValueError(
            "Unknown named credential; provision it with team-builder credential first"
        )
    check_harness_credential(manager.root, harness, op["credential"])
    agent["harness_credential"] = op["credential"]
    manager.save_agent(agent)
    # Stopped agents read the new credential when they next start.
    if agent["state"] == "running":
        manager.launch(agent)
    return {
        "agent": agent["id"],
        "harness_credential": op["credential"],
        "state": agent["state"],
    }


def operator_token(secrets):
    # COA's MCP bearer token cannot authorize local-operator maintenance.
    return hmac.new(
        secrets["admin"].encode(),
        b"team-builder-local-harness-credential-v1",
        hashlib.sha256,
    ).hexdigest()


def operator_apply(manager, operation, request_id):
    from .models import ConfigureHarnessCredential

    op = ConfigureHarnessCredential.model_validate(operation).model_dump()
    identifier = "operator-harness/" + str(uuid.UUID(request_id))
    manager.registry.bind(identifier, [op])
    previous = manager.registry.operation(identifier, op)
    if previous["state"] == "complete":
        return json.loads(previous["result"])
    try:
        result = assign_harness_credential(manager, op)
    except Exception:
        manager.registry.outcome(
            identifier,
            "failed",
            {"error": "Harness credential reconciliation failed; retry"},
        )
        raise
    manager.registry.outcome(identifier, "complete", result)
    return result
