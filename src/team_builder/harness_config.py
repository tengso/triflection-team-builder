"""Per-harness CLI configuration written inside the worker container.

buzz-acp owns the Buzz connection, sessions, and replies; this module only
prepares each harness CLI's config files and managed skills.
"""

import json
from pathlib import Path

from .worker_config import install_skills


def _load(managed):
    return json.loads((managed / "harness.json").read_text())


class Pi:
    name = "pi"
    config_path = Path(".pi/agent/models.json")
    skills_root = Path(".pi/agent/skills")
    instructions_path = None

    def write_config(self, config, home):
        if config.get("mcp_servers"):
            raise ValueError("pi agents do not support MCP connections")
        if config["provider"] not in ("openrouter", "custom"):
            raise ValueError(
                "pi requires the shared OpenRouter or custom provider; "
                "a direct OpenAI key cannot be used"
            )
        model = {
            "id": config["model"],
            "name": config["model"],
            "input": ["text"],
        }
        # pi treats a bare apiKey string as a literal secret, not an env
        # reference ("$VAR" is the env syntax), so write the resolved key.
        key = config.get("key_value") or "$" + config["key_env"]
        path = home / self.config_path
        path.parent.mkdir(parents=True, exist_ok=True)
        if config["provider"] == "openrouter":
            providers = {
                "openrouter": {
                    "baseUrl": "https://openrouter.ai/api/v1",
                    "api": "openai-completions",
                    "apiKey": key,
                    "models": [model],
                }
            }
        else:
            providers = {
                "team": {
                    "baseUrl": config["base_url"],
                    "api": "openai-completions",
                    "apiKey": key,
                    "models": [model],
                }
            }
        path.write_text(json.dumps({"providers": providers}, indent=2) + "\n")
        path.chmod(0o600)
        settings = home / ".pi/agent/settings.json"
        provider = "openrouter" if config["provider"] == "openrouter" else "team"
        settings.write_text(
            json.dumps(
                {
                    "defaultProvider": provider,
                    "defaultModel": config["model"],
                },
                indent=2,
            )
            + "\n"
        )


class Codex:
    name = "codex"
    config_path = Path(".codex/config.toml")
    skills_root = Path(".codex/skills")
    instructions_path = Path(".codex/AGENTS.md")

    def write_config(self, config, home):
        lines = [
            'approval_policy = "never"',
            'sandbox_mode = "danger-full-access"',
            f'model = "{config["model"]}"',
        ]
        provider = config["provider"]
        if provider == "openai":
            lines.append('model_provider = "openai"')
        else:
            lines.append('model_provider = "team"')
            if provider == "openrouter":
                base_url = "https://openrouter.ai/api/v1"
                key_env = "OPENROUTER_API_KEY"
            else:
                base_url = config["base_url"]
                key_env = "OPENAI_API_KEY"
            lines.append("[model_providers.team]")
            lines.append('name = "Team"')
            lines.append(f'base_url = "{base_url}"')
            lines.append(f'env_key = "{key_env}"')
            lines.append('wire_api = "responses"')
            lines.append('web_search = "disabled"')
        lines.append("")
        for name, server in config.get("mcp_servers", {}).items():
            table = f"[mcp_servers.{name}]"
            if "url" in server:
                lines += [table, f'url = "{server["url"]}"']
                if server.get("headers"):
                    lines.append(f"{table[:-1]}.http_headers]")
                    for key, value in server["headers"].items():
                        lines.append(f'{key} = "{value}"')
                if server.get("tools"):
                    quoted = ", ".join(f'"{t}"' for t in server["tools"]["include"])
                    lines.append(f"enabled_tools = [{quoted}]")
            else:
                lines += [table, f'command = "{server["command"]}"']
                if server.get("args"):
                    quoted = ", ".join(f'"{a}"' for a in server["args"])
                    lines.append(f"args = [{quoted}]")
                if server.get("env"):
                    lines.append(f"{table[:-1]}.env]")
                    for key, value in server["env"].items():
                        lines.append(f'{key} = "{value}"')
            lines.append("")
        path = home / self.config_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines))


class Devin:
    name = "devin"
    config_path = Path(".config/devin/config.json")
    skills_root = Path(".config/devin/skills")
    instructions_path = Path(".config/devin/AGENTS.md")

    def write_config(self, config, home):
        path = home / self.config_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "model": {"name": config["model"]},
                },
                indent=2,
            )
            + "\n"
        )
        servers = {}
        for name, server in config.get("mcp_servers", {}).items():
            if "url" in server:
                entry = {"url": server["url"]}
                if server.get("headers"):
                    entry["headers"] = dict(server["headers"])
            else:
                entry = {
                    "command": server["command"],
                    "args": list(server.get("args", [])),
                }
                if server.get("env"):
                    entry["env"] = dict(server["env"])
            servers[name] = entry
        if servers:
            (home / ".config/devin/mcp_config.json").write_text(
                json.dumps({"mcpServers": servers}, indent=2) + "\n"
            )


class Auggie:
    name = "auggie"
    config_path = Path(".augment/settings.json")
    skills_root = Path(".augment/skills")
    instructions_path = Path(".augment/rules/team-builder.md")

    def write_config(self, config, home):
        settings = {}
        if config.get("model"):
            settings["defaultModel"] = config["model"]
        servers = {}
        for name, server in config.get("mcp_servers", {}).items():
            if "url" in server:
                entry = {"type": "http", "url": server["url"]}
                if server.get("headers"):
                    entry["headers"] = dict(server["headers"])
            else:
                entry = {
                    "command": server["command"],
                    "args": list(server.get("args", [])),
                }
                if server.get("env"):
                    entry["env"] = dict(server["env"])
            servers[name] = entry
        if servers:
            settings["mcpServers"] = servers
        path = home / self.config_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings, indent=2) + "\n")
        path.chmod(0o600)


def _toml(value):
    # JSON string and array syntax is valid TOML for the values written here.
    if isinstance(value, dict):
        return (
            "{"
            + ", ".join(f"{json.dumps(k)} = {_toml(v)}" for k, v in value.items())
            + "}"
        )
    return json.dumps(value)


class Grok:
    name = "grok"
    config_path = Path(".grok/config.toml")
    skills_root = Path(".grok/skills")
    instructions_path = Path(".grok/rules/team-builder.md")

    def write_config(self, config, home):
        from .storage import private_write

        lines = ["[cli]", "auto_update = false", ""]
        lines += ["[features]", 'telemetry = "off"', "ask_user_question = false", ""]
        if config.get("api_key_auth"):
            # A saved subscription login would otherwise win over XAI_API_KEY.
            lines += ["[auth]", 'preferred_method = "api_key"', ""]
        from .runtime import GROK_DEFAULT_MODEL

        if config.get("model") and config["model"] != GROK_DEFAULT_MODEL:
            lines += ["[models]", f"default = {_toml(config['model'])}", ""]
        # Only team-managed rules, skills and MCP servers apply.
        for vendor in ("claude", "cursor"):
            lines.append(f"[compat.{vendor}]")
            lines += [
                f"{cell} = false"
                for cell in ("agents", "hooks", "mcps", "rules", "skills")
            ]
            lines.append("")
        lines += ["[compat.codex]", "hooks = false", "skills = false", ""]
        for name, server in config.get("mcp_servers", {}).items():
            lines.append(f"[mcp_servers.{json.dumps(name)}]")
            if "url" in server:
                lines.append(f"url = {_toml(server['url'])}")
                if server.get("headers"):
                    lines.append(f"headers = {_toml(dict(server['headers']))}")
                # Grok has no per-server allowlist: a non-empty list exposes every
                # tool, and an empty one (no tools approved) disables the server.
                if "tools" in server and not server["tools"].get("include"):
                    lines.append("enabled = false")
            else:
                lines.append(f"command = {_toml(server['command'])}")
                lines.append(f"args = {_toml(list(server.get('args', [])))}")
                if server.get("env"):
                    lines.append(f"env = {_toml(dict(server['env']))}")
            lines.append("")
        private_write(home / self.config_path, "\n".join(lines).encode())


class OpenCode:
    name = "opencode"
    config_path = Path(".config/opencode/opencode.json")
    skills_root = Path(".agents/skills")
    instructions_path = None

    def write_config(self, config, home):
        from .storage import private_write

        if config.get("mcp_servers"):
            raise ValueError("OpenCode agents do not support MCP connections")
        endpoint = {
            "custom": config.get("base_url"),
            "openrouter": "https://openrouter.ai/api/v1",
            "openai": "https://api.openai.com/v1",
        }.get(config["provider"])
        if not endpoint:
            raise ValueError("OpenCode requires an OpenAI-compatible endpoint")
        model = config["model"]
        private_write(
            home / self.config_path,
            {
                "model": "team/" + model,
                "providers": {
                    "team": {
                        "name": "Team",
                        "env": [config["key_env"]],
                        "package": "@opencode/ai/providers/openai-compatible",
                        "settings": {"baseURL": endpoint},
                        "models": {model: {"name": model}},
                    }
                },
                "permissions": [
                    {"action": a, "resource": "*", "effect": "allow"}
                    for a in ("shell", "edit", "read")
                ],
            },
        )


class Agy:
    name = "agy"
    config_path = Path(".gemini/antigravity-cli/settings.json")
    skills_root = Path(".gemini/config/skills")
    instructions_path = None

    def write_config(self, config, home):
        from .storage import private_write

        settings_path = home / self.config_path
        settings = {}
        if settings_path.is_file():
            try:
                loaded = json.loads(settings_path.read_text())
                if isinstance(loaded, dict):
                    settings = loaded
            except (OSError, ValueError):
                settings = {}
        # Disable Antigravity's inner bwrap terminal sandbox and permission prompts;
        # the isolated Docker worker container is the security boundary.
        settings["toolPermission"] = "always-proceed"
        if settings.get("modelProvider") == "gemini":
            settings.pop("modelProvider", None)
        private_write(settings_path, settings)

        auth_state = home / ".gemini/antigravity-cli/cache/acp-auth-state.json"
        if not auth_state.is_file():
            private_write(auth_state, {"methodId": "oauth-personal"})

        servers = {}
        for name, server in config.get("mcp_servers", {}).items():
            if "url" in server:
                entry = {"url": server["url"]}
                if server.get("headers"):
                    entry["headers"] = dict(server["headers"])
                if "tools" in server:
                    allowed = list(server["tools"].get("include", []))
                    if allowed:
                        entry["enabledTools"] = allowed
                    else:
                        entry["disabled"] = True
            else:
                entry = {
                    "command": server["command"],
                    "args": list(server.get("args", [])),
                }
                if server.get("env"):
                    entry["env"] = dict(server["env"])
            servers[name] = entry
        private_write(home / ".gemini/config/mcp_config.json", {"mcpServers": servers})


def grok_login(argv=None, *, managed=Path("/run/team")):
    """Sign a grok agent in with a Grok subscription (device code), then restart."""
    import os
    import subprocess

    env = dict(os.environ)
    try:
        values = json.loads((Path(managed) / "env.json").read_text())
    except (OSError, ValueError):
        values = {}
    if values.get("XAI_API_KEY"):
        print(
            "This agent uses a stored xAI API key. To use a Grok subscription instead, "
            "create the agent without harness_credential.",
            flush=True,
        )
        return 1
    for key in ("HOME", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"):
        for name in (key, key.lower()):
            if name in values:
                env[name] = str(values[name])
    env["GROK_DISABLE_AUTOUPDATER"] = "1"
    result = subprocess.run(
        argv or ["grok", "login", "--device-auth"], env=env, check=False
    )
    if result.returncode == 0:
        try:
            from .worker_supervisor import request_restart

            request_restart()
            print("Grok sign-in saved; restarting agent gateway.", flush=True)
        except (OSError, ValueError, RuntimeError):
            print(
                "Grok sign-in saved; restart the agent gateway if it was already running.",
                flush=True,
            )
    return result.returncode


DRIVERS = {
    "pi": Pi(),
    "codex": Codex(),
    "devin": Devin(),
    "opencode": OpenCode(),
    "agy": Agy(),
    "auggie": Auggie(),
    "grok": Grok(),
}


def prepare(managed, env, state):
    """Write the harness CLI's config files and managed skills."""
    config = _load(managed)
    harness = config["harness"]
    if harness not in DRIVERS:
        raise ValueError(f"Unknown harness: {harness}")
    home = Path(env["HOME"])
    driver = DRIVERS[harness]
    key_env = config.get("key_env")
    if key_env and env.get(key_env):
        config = {**config, "key_value": env[key_env]}
    driver.write_config(config, home)
    if driver.instructions_path:
        soul = (state / "SOUL.md").read_text()
        if harness == "codex":
            soul += (
                "\n\nYou run non-interactively inside a chat bridge: answer "
                "directly in your final message. Do not ask the user questions "
                "and do not call tools such as request_user_input; no user can "
                "respond.\n"
            )
        target = home / driver.instructions_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(soul)
    if driver.skills_root:
        install_skills(state, managed, root=home / driver.skills_root)
