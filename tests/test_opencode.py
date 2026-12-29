import json

import pytest

from team_builder.harness_config import OpenCode
from team_builder.runtime import HARNESSES


def test_opencode_managed_provider(tmp_path):
    driver = OpenCode()
    config = {
        "provider": "custom",
        "base_url": "https://gateway.example/v1",
        "key_env": "OPENAI_API_KEY",
        "key_value": "sample-not-for-disk",
        "model": "provider/model",
    }
    driver.write_config(config, tmp_path)
    path = tmp_path / driver.config_path
    assert path.stat().st_mode & 0o777 == 0o600
    assert config["key_value"] not in path.read_text()
    doc = json.loads(path.read_text())
    assert doc["model"] == "team/provider/model"
    team = doc["providers"]["team"]
    assert team["env"] == ["OPENAI_API_KEY"]
    assert team["settings"]["baseURL"] == config["base_url"]
    assert list(team["models"]) == ["provider/model"]
    assert HARNESSES["opencode"]["acp"] == ["opencode", "acp"]


@pytest.mark.parametrize(
    "provider,url",
    [
        ("openrouter", "https://openrouter.ai/api/v1"),
        ("openai", "https://api.openai.com/v1"),
    ],
)
def test_opencode_shared_endpoint(tmp_path, provider, url):
    driver = OpenCode()
    driver.write_config(
        {"provider": provider, "model": "example", "key_env": "TEST_KEY"}, tmp_path
    )
    doc = json.loads((tmp_path / driver.config_path).read_text())
    assert doc["providers"]["team"]["settings"]["baseURL"] == url


def test_opencode_rejects_unimplemented_mcp(tmp_path):
    config = {"provider": "custom", "mcp_servers": {"test": {"tools": {"include": []}}}}
    with pytest.raises(ValueError, match="do not support MCP"):
        OpenCode().write_config(config, tmp_path)
    assert not (tmp_path / OpenCode.config_path).exists()
