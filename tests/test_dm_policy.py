from team_builder.dm_policy import approved_relay, grant
from team_builder.storage import private_write


def test_worker_ignores_ambient_grant(tmp_path, monkeypatch):
    from team_builder.worker import config

    key = "BUZZ_ACP_COMMUNITY_DM_RELAY"
    monkeypatch.setenv(key, "a" * 64)
    private_write(tmp_path / "env.json", {})
    assert key not in config(tmp_path)
    private_write(tmp_path / "env.json", {key: "b" * 64})
    assert config(tmp_path)[key] == "b" * 64


def test_pinned_grant(tmp_path):
    config = {"relay": "a" * 64}
    agent = {"id": "peggie", "pubkey": "b" * 64, "harness": "hermes"}
    path = tmp_path / "community-dms.json"
    assert not approved_relay(tmp_path, config, agent)
    path.write_text("{")
    assert not approved_relay(tmp_path, config, agent)
    entry = grant(config, agent)
    private_write(path, {"peggie": entry, "coa": entry})
    assert approved_relay(tmp_path, config, agent) == config["relay"]
    assert not approved_relay(tmp_path, {"relay": "c" * 64}, agent)
    for change in (
        {"id": "coa"},
        {"id": "other"},
        {"pubkey": "d" * 64},
        {"deployments": ["prod"]},
        {"release_agent": True},
        {"harness": "pi"},
    ):
        assert not approved_relay(tmp_path, config, {**agent, **change})
    private_write(path, {})
    assert not approved_relay(tmp_path, config, agent)
