import json

import pytest

from team_builder.address import authority, set_address, validate_address


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://HappyValley.Example.com/", "https://happyvalley.example.com"),
        ("https://team.example.com:8443", "https://team.example.com:8443"),
        ("http://100.114.208.77:3100", "http://100.114.208.77:3100"),
    ],
)
def test_validate_address(url, expected):
    assert validate_address(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://1.2.3.4",  # https needs a DNS name
        "https://user:pw@team.example.com",
        "https://team.example.com/path",
        "https://team.example.com?x=1",
        "ftp://team.example.com",
        "http://localhost:3100",
        "http://0.0.0.0:3100",
        "wss://team.example.com",
    ],
)
def test_reject_address(url):
    with pytest.raises(ValueError):
        validate_address(url)


def test_authority_matches_the_relay_host_key():
    assert authority("https://team.example.com") == "team.example.com"
    assert authority("https://team.example.com:443") == "team.example.com"
    assert authority("http://100.114.208.77:3100") == "100.114.208.77:3100"
    assert authority("https://team.example.com:8443") == "team.example.com:8443"
    with pytest.raises(ValueError):
        authority("http://bad'host:3100")


class FakeDocker:
    def __init__(self, host="100.114.208.77:3100", label="1", fail_restart=0):
        self.host, self.label, self.fail_restart, self.calls = (
            host,
            label,
            fail_restart,
            [],
        )

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        if args[:3] == ["docker", "image", "inspect"]:
            return self.label
        if "psql" in args:
            sql = args[-1]
            if sql.startswith("SELECT"):
                return self.host
            new = sql.split("SET host = '")[1].split("'")[0]
            old = sql.split("lower(host) = lower('")[1].split("'")[0]
            if self.host == old:
                self.host = new
                return "1"
            return "0"
        if "up" in args and "relay" in args and self.fail_restart:
            self.fail_restart -= 1
            raise RuntimeError("docker compose failed (exit 1)")
        return ""


def _install(tmp_path, **extra):
    config = {
        "host_root": str(tmp_path),
        "advertised_url": "http://100.114.208.77:3100",
        "internal_url": "http://relay:3000",
        "images": {"relay": "sha256:abc"},
        **extra,
    }
    (tmp_path / "config.json").write_text(json.dumps(config))
    (tmp_path / "secrets.json").write_text("{}")
    (tmp_path / "compose.yaml").write_text("old: compose\n")
    return config


def render(config, secrets):
    return "RELAY_URL: " + config["advertised_url"].replace(
        "https://", "wss://"
    ).replace("http://", "ws://")


def test_set_public_https_address(tmp_path):
    _install(tmp_path)
    docker, out = FakeDocker(), []
    set_address(
        tmp_path,
        "https://happyvalley.3flection.com",
        docker,
        render,
        out.append,
        clock=lambda: 1000,
    )
    assert docker.host == "happyvalley.3flection.com"
    assert (
        json.loads((tmp_path / "config.json").read_text())["advertised_url"]
        == "https://happyvalley.3flection.com"
    )
    assert (
        tmp_path / "compose.yaml"
    ).read_text() == "RELAY_URL: wss://happyvalley.3flection.com"
    backup = tmp_path / "upgrades" / "address-1000"
    assert (
        json.loads((backup / "config.json").read_text())["advertised_url"]
        == "http://100.114.208.77:3100"
    )
    assert (backup / "compose.yaml").read_text() == "old: compose\n"
    ups = [c for c in docker.calls if "up" in c]
    assert ups[0][-1] == "relay" and ups[-1][-1] == "manager"
    # idempotent: running it again changes nothing
    docker.calls.clear()
    set_address(
        tmp_path, "https://happyvalley.3flection.com/", docker, render, out.append
    )
    assert not any("psql" in c for c in docker.calls)


def test_failed_restart_restores_host_files_and_services(tmp_path):
    _install(tmp_path)
    docker = FakeDocker(fail_restart=1)
    with pytest.raises(RuntimeError):
        set_address(
            tmp_path,
            "https://happyvalley.3flection.com",
            docker,
            render,
            lambda m: None,
            clock=lambda: 7,
        )
    assert docker.host == "100.114.208.77:3100"
    assert (
        json.loads((tmp_path / "config.json").read_text())["advertised_url"]
        == "http://100.114.208.77:3100"
    )
    assert (tmp_path / "compose.yaml").read_text() == "old: compose\n"
    assert (
        sum(1 for c in docker.calls if "up" in c and "relay" in c) == 2
    )  # failed attempt + restore


@pytest.mark.parametrize(
    "kwargs, docker, message",
    [
        ({"internal_url": None}, FakeDocker(), "internal URL"),
        ({}, FakeDocker(label=""), "io.team-builder.public-https"),
        ({}, FakeDocker(host="other:1"), "exactly one active community"),
    ],
)
def test_refuses_unsafe_moves(tmp_path, kwargs, docker, message):
    _install(tmp_path, **kwargs)
    with pytest.raises(ValueError, match=message):
        set_address(
            tmp_path,
            "https://happyvalley.3flection.com",
            docker,
            render,
            lambda m: None,
        )
    assert (
        json.loads((tmp_path / "config.json").read_text())["advertised_url"]
        == "http://100.114.208.77:3100"
    )


def test_count_mismatch_after_rename_restores_everything(tmp_path):
    """Regression (Happy Valley 2026-12-17): a failure right after the rename used to
    leave the new host in the database with the old config and relay."""
    _install(tmp_path)

    class Odd(FakeDocker):
        def __call__(self, args, **kwargs):
            out = super().__call__(args, **kwargs)
            if (
                "psql" in args
                and "happyvalley" in args[-1].split("SET host = ")[-1][:30]
                and out == "1"
            ):
                return "3"  # the forward move reports a wrong count after committing
            return out

    docker = Odd()
    with pytest.raises(RuntimeError, match="touched 3 rows"):
        set_address(
            tmp_path,
            "https://happyvalley.3flection.com",
            docker,
            render,
            lambda m: None,
        )
    assert docker.host == "100.114.208.77:3100"
    assert (
        json.loads((tmp_path / "config.json").read_text())["advertised_url"]
        == "http://100.114.208.77:3100"
    )
