import json
import os

import pytest

from team_builder import harness_config
from team_builder.storage import private_write


def managed(tmp_path, harness="pi", provider="openrouter", mcp=None, skills=None):
    directory = tmp_path / "managed"
    config = {
        "harness": harness,
        "agent_id": "a",
        "agent_name": "Agent",
        "model": "m1",
        "provider": provider,
        "base_url": "https://llm.local/v1" if provider == "custom" else None,
        "key_env": "OPENROUTER_API_KEY",
        "relay_url": "http://relay",
        "channels": ["c1"],
        "owner": "o" * 64,
        "mcp_servers": mcp or {},
    }
    private_write(directory / "harness.json", config)
    private_write(directory / "SOUL.md", b"You are Agent.")
    private_write(directory / "skills.json", skills or {})
    return directory


def environment(tmp_path):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return {**dict(os.environ), "HOME": str(home)}


def test_pi_prepare_writes_models_and_skills(tmp_path):
    m = managed(
        tmp_path,
        skills={"review": "---\nname: team-managed-review\n---\nReview"},
    )
    env = environment(tmp_path)
    state = tmp_path / "state"
    private_write(state / "SOUL.md", (m / "SOUL.md").read_bytes())
    harness_config.prepare(m, env, state)
    home = tmp_path / "home"
    skill = home / ".pi/agent/skills/team-managed-review/SKILL.md"
    assert "Review" in skill.read_text()
    private_write(m / "skills.json", {})
    harness_config.prepare(m, env, state)
    assert not skill.exists()


def test_pi_api_key_literal_and_env_fallback(tmp_path):
    m = managed(tmp_path)
    env = environment(tmp_path)
    env["OPENROUTER_API_KEY"] = "sk-or-secret"
    state = tmp_path / "state"
    private_write(state / "SOUL.md", (m / "SOUL.md").read_bytes())
    harness_config.prepare(m, env, state)
    models_path = tmp_path / "home/.pi/agent/models.json"
    models = json.loads(models_path.read_text())
    assert models["providers"]["openrouter"]["apiKey"] == "sk-or-secret"
    assert models_path.stat().st_mode & 0o777 == 0o600

    env.pop("OPENROUTER_API_KEY")
    harness_config.prepare(m, env, state)
    models = json.loads(models_path.read_text())
    assert models["providers"]["openrouter"]["apiKey"] == "$OPENROUTER_API_KEY"


def test_pi_custom_provider_and_mcp_rejection(tmp_path):
    m = managed(tmp_path, provider="custom", mcp={"x": {"url": "https://u"}})
    env = environment(tmp_path)
    state = tmp_path / "state"
    private_write(state / "SOUL.md", (m / "SOUL.md").read_bytes())
    with pytest.raises(ValueError, match="do not support MCP"):
        harness_config.prepare(m, env, state)
    m2 = managed(tmp_path / "second", provider="custom")
    private_write(state / "SOUL.md", (m2 / "SOUL.md").read_bytes())
    harness_config.prepare(m2, env, state)
    models = json.loads((tmp_path / "home/.pi/agent/models.json").read_text())
    team = models["providers"]["team"]
    assert team["baseUrl"] == "https://llm.local/v1"
    assert team["models"][0]["id"] == "m1"
    m3 = managed(tmp_path / "third")
    private_write(state / "SOUL.md", (m3 / "SOUL.md").read_bytes())
    harness_config.prepare(m3, env, state)
    models = json.loads((tmp_path / "home/.pi/agent/models.json").read_text())
    assert (
        models["providers"]["openrouter"]["baseUrl"] == "https://openrouter.ai/api/v1"
    )


def test_codex_config(tmp_path):
    m = managed(
        tmp_path,
        harness="codex",
        provider="openrouter",
        mcp={
            "search": {"url": "https://example.com/mcp", "headers": {"A": "b"}},
            "local": {"command": "/bin/x", "args": ["-y"], "env": {"K": "v"}},
        },
        skills={"s1": "---\nname: team-managed-s1\n---\nSkill"},
    )
    env = environment(tmp_path)
    state = tmp_path / "state"
    private_write(state / "SOUL.md", (m / "SOUL.md").read_bytes())
    harness_config.prepare(m, env, state)
    home = tmp_path / "home"
    config = (home / ".codex/config.toml").read_text()
    assert 'model_provider = "team"' in config
    assert 'name = "Team"' in config
    assert 'base_url = "https://openrouter.ai/api/v1"' in config
    assert 'env_key = "OPENROUTER_API_KEY"' in config
    assert 'wire_api = "responses"' in config
    assert 'web_search = "disabled"' in config
    assert (
        "[mcp_servers.search]" in config and 'url = "https://example.com/mcp"' in config
    )
    assert "[mcp_servers.search.http_headers]" in config
    assert "[mcp_servers.local]" in config and 'command = "/bin/x"' in config
    assert "[mcp_servers.local.env]" in config and 'K = "v"' in config
    instructions = (home / ".codex/AGENTS.md").read_text()
    assert instructions.startswith("You are Agent.")
    assert "non-interactively" in instructions
    assert (home / ".codex/skills/team-managed-s1/SKILL.md").exists()


def test_codex_openai_and_custom_config(tmp_path):
    for provider, expected in (
        ("openai", ['model_provider = "openai"']),
        (
            "custom",
            [
                'base_url = "https://llm.local/v1"',
                'env_key = "OPENAI_API_KEY"',
            ],
        ),
    ):
        directory = tmp_path / provider
        m = managed(directory, harness="codex", provider=provider)
        env = environment(directory)
        state = directory / "state"
        private_write(state / "SOUL.md", (m / "SOUL.md").read_bytes())
        harness_config.prepare(m, env, state)
        config = (directory / "home/.codex/config.toml").read_text()
        for line in expected:
            assert line in config


def test_devin_prepare(tmp_path):
    m = managed(
        tmp_path,
        harness="devin",
        mcp={"svc": {"command": "/bin/x", "args": [], "env": {"K": "v"}}},
        skills={"s1": "---\nname: team-managed-s1\n---\nSkill"},
    )
    env = environment(tmp_path)
    state = tmp_path / "state"
    private_write(state / "SOUL.md", (m / "SOUL.md").read_bytes())
    harness_config.prepare(m, env, state)
    home = tmp_path / "home"
    assert (home / ".config/devin/AGENTS.md").read_text() == "You are Agent."
    servers = json.loads((home / ".config/devin/mcp_config.json").read_text())
    assert servers["mcpServers"]["svc"]["command"] == "/bin/x"
    assert (home / ".config/devin/skills/team-managed-s1/SKILL.md").exists()


def test_auggie_prepare(tmp_path):
    m = managed(
        tmp_path,
        harness="auggie",
        mcp={
            "svc": {"command": "/bin/x", "args": [], "env": {"K": "v"}},
            "web": {"url": "https://mcp.local/mcp", "headers": {"A": "b"}},
        },
        skills={"s1": "---\nname: team-managed-s1\n---\nSkill"},
    )
    env = environment(tmp_path)
    state = tmp_path / "state"
    private_write(state / "SOUL.md", (m / "SOUL.md").read_bytes())
    harness_config.prepare(m, env, state)
    home = tmp_path / "home"
    assert (home / ".augment/rules/team-builder.md").read_text() == "You are Agent."
    settings = json.loads((home / ".augment/settings.json").read_text())
    assert settings["defaultModel"] == "m1"
    assert settings["mcpServers"]["svc"] == {
        "command": "/bin/x",
        "args": [],
        "env": {"K": "v"},
    }
    assert settings["mcpServers"]["web"] == {
        "type": "http",
        "url": "https://mcp.local/mcp",
        "headers": {"A": "b"},
    }
    assert (home / ".augment/skills/team-managed-s1/SKILL.md").exists()


def test_auggie_without_model_keeps_cli_default(tmp_path):
    m = managed(tmp_path, harness="auggie")
    config = json.loads((m / "harness.json").read_text())
    private_write(m / "harness.json", {**config, "model": None})
    env = environment(tmp_path)
    state = tmp_path / "state"
    private_write(state / "SOUL.md", (m / "SOUL.md").read_bytes())
    harness_config.prepare(m, env, state)
    assert json.loads((tmp_path / "home/.augment/settings.json").read_text()) == {}


def test_grok_prepare(tmp_path):
    import tomllib

    m = managed(
        tmp_path,
        harness="grok",
        mcp={
            "svc": {"command": "/bin/x", "args": ["-a"], "env": {"K": 'v"q'}},
            "web.x": {
                "url": "https://mcp.local/mcp",
                "headers": {"Authorization": "Bearer t"},
                "tools": {"include": ["a"]},
            },
            "none": {"url": "https://mcp.local/none", "tools": {"include": []}},
        },
        skills={"s1": "---\nname: team-managed-s1\n---\nSkill"},
    )
    env = environment(tmp_path)
    state = tmp_path / "state"
    private_write(state / "SOUL.md", (m / "SOUL.md").read_bytes())
    harness_config.prepare(m, env, state)
    home = tmp_path / "home"
    assert (home / ".grok/rules/team-builder.md").read_text() == "You are Agent."
    assert "Skill" in (home / ".grok/skills/team-managed-s1/SKILL.md").read_text()
    path = home / ".grok/config.toml"
    assert path.stat().st_mode & 0o777 == 0o600
    config = tomllib.loads(path.read_text())
    assert config["models"] == {"default": "m1"}
    assert config["cli"] == {"auto_update": False}
    assert config["features"] == {"telemetry": "off", "ask_user_question": False}
    assert "auth" not in config
    for vendor in ("claude", "cursor"):
        assert not any(config["compat"][vendor].values())
    assert config["compat"]["codex"] == {"hooks": False, "skills": False}
    assert config["mcp_servers"]["svc"] == {
        "command": "/bin/x",
        "args": ["-a"],
        "env": {"K": 'v"q'},
    }
    assert config["mcp_servers"]["web.x"] == {
        "url": "https://mcp.local/mcp",
        "headers": {"Authorization": "Bearer t"},
    }
    assert config["mcp_servers"]["none"] == {
        "url": "https://mcp.local/none",
        "enabled": False,
    }


def test_grok_api_key_pins_auth_and_no_model_keeps_default(tmp_path):
    import tomllib

    m = managed(tmp_path, harness="grok")
    config = json.loads((m / "harness.json").read_text())
    private_write(
        m / "harness.json", {**config, "model": "default", "api_key_auth": True}
    )
    env = environment(tmp_path)
    state = tmp_path / "state"
    private_write(state / "SOUL.md", (m / "SOUL.md").read_bytes())
    harness_config.prepare(m, env, state)
    written = tomllib.loads((tmp_path / "home/.grok/config.toml").read_text())
    assert written["auth"] == {"preferred_method": "api_key"}
    assert "models" not in written
    assert "mcp_servers" not in written


def test_grok_login(tmp_path, monkeypatch, capsys):
    import subprocess

    calls = []
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda argv, env, check: (
            calls.append((argv, env)) or subprocess.CompletedProcess(argv, 0)
        ),
    )
    restarts = []
    monkeypatch.setattr(
        "team_builder.worker_supervisor.request_restart", lambda: restarts.append(1)
    )
    private_write(
        tmp_path / "env.json",
        {
            "HOME": "/home/agent",
            "HTTPS_PROXY": "http://proxy:3128",
            "BUZZ_PRIVATE_KEY": "k",
        },
    )
    assert harness_config.grok_login(managed=tmp_path) == 0
    argv, env = calls[0]
    assert argv == ["grok", "login", "--device-auth"]
    assert env["HOME"] == "/home/agent"
    assert env["HTTPS_PROXY"] == "http://proxy:3128"
    assert env["GROK_DISABLE_AUTOUPDATER"] == "1"
    assert env.get("BUZZ_PRIVATE_KEY") != "k"
    assert restarts == [1]
    private_write(tmp_path / "env.json", {"XAI_API_KEY": "xai-1"})
    assert harness_config.grok_login(managed=tmp_path) == 1
    assert len(calls) == 1
    assert "stored xAI API key" in capsys.readouterr().out


def test_unknown_harness_rejected(tmp_path):
    m = managed(tmp_path)
    private_write(m / "harness.json", {"harness": "bogus"})
    env = environment(tmp_path)
    with pytest.raises(ValueError, match="Unknown harness"):
        harness_config.prepare(m, env, tmp_path / "state")
