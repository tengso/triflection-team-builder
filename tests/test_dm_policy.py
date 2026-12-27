from team_builder.dm_policy import approved_relay, dm_environment, grant
from team_builder.storage import private_write


def test_worker_ignores_ambient_grant(tmp_path, monkeypatch):
    from team_builder.worker import config

    key = "BUZZ_ACP_COMMUNITY_DM_RELAY"
    monkeypatch.setenv("BUZZ_ACP_TEAM_OWNER_DM", "a" * 64 + ":" + "b" * 64)
    monkeypatch.setenv(key, "a" * 64)
    private_write(tmp_path / "env.json", {})
    assert key not in config(tmp_path)
    assert "BUZZ_ACP_TEAM_OWNER_DM" not in config(tmp_path)
    private_write(tmp_path / "env.json", {key: "b" * 64})
    assert config(tmp_path)[key] == "b" * 64


def test_team_owner_is_pinned_and_not_community(tmp_path):
    cfg = {"relay": "a" * 64, "owner": "b" * 64}
    agent = {"id": "ada", "pubkey": "c" * 64, "harness": "opencode"}
    path = tmp_path / "community-dms.json"
    assert not grant(cfg, agent)
    assert not dm_environment(tmp_path, cfg, agent)
    entry = grant(cfg, agent, "team-owner")
    private_write(path, {"ada": entry})
    assert dm_environment(tmp_path, cfg, agent) == {
        "BUZZ_ACP_TEAM_OWNER_DM": cfg["relay"] + ":" + cfg["owner"]
    }
    assert not approved_relay(tmp_path, cfg, agent)
    for field in ("owner", "relay"):
        assert not dm_environment(tmp_path, {**cfg, field: "d" * 64}, agent)
        assert not grant({**cfg, field: ""}, agent, "team-owner")
    for change in (
        {"id": "coa"},
        {"pubkey": "d" * 64},
        {"harness": "hermes"},
        {"harness": "pi"},
        {"deployments": ["prod"]},
        {"release_agent": True},
    ):
        assert not dm_environment(tmp_path, cfg, {**agent, **change})
    for invalid in (
        None,
        {},
        {**entry, "mode": "community"},
        {"relay": cfg["relay"], "pubkey": agent["pubkey"]},
    ):
        private_write(path, {"ada": invalid})
        assert not dm_environment(tmp_path, cfg, agent)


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
