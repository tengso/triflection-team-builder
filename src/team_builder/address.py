"""Change the community's client-facing address, e.g. to a public HTTPS name.

The relay binds every request to a community by its host and accepts NIP-42/NIP-98
signatures only for that host, so the address is part of the community's identity.
``team-builder address set --url https://team.example.com`` moves an installation
that has a separate ``--internal-url`` (agents keep using it) to a new address:

1. checks the URL, the internal URL and the relay image's capability;
2. backs up ``config.json`` and ``compose.yaml``;
3. renames the community host in the relay database (one row, exact match);
4. re-renders ``compose.yaml`` (``RELAY_URL``/media links follow the address) and
   recreates the relay, then restarts the manager.

Any failure after step 3 restores the host, the files and the services. A TLS
front (e.g. host nginx with a certificate) must already forward the public name to
the relay's published port, passing the Host header unchanged.
"""

import fcntl
import ipaddress
import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from .storage import private_write

CAPABILITY = "io.team-builder.public-https"
_AUTHORITY = re.compile(r"^[a-z0-9.\-]+(:[0-9]{1,5})?$")


def validate_address(url):
    """``https://host[:port]`` (a DNS name) or the original ``http://host:port`` form."""
    error = "Use an https://host or http://host:port URL without credentials, path, query, or fragment"
    parts = urlsplit((url or "").strip())
    try:
        port = parts.port
    except ValueError:
        raise ValueError(error) from None
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or port == 0
    ):
        raise ValueError(error)
    host = parts.hostname.lower().rstrip(".")
    if host == "localhost":
        raise ValueError("A client-facing address cannot be localhost")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if parts.scheme == "https" and address is not None:
        raise ValueError(
            "An https address needs a DNS name with a certificate, not an IP address"
        )
    if address is not None and (
        address.version != 4 or address.is_unspecified or address.is_multicast
    ):
        raise ValueError(error)
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "")


def authority(url):
    """The relay's host key for a URL: lowercase host, default port dropped."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    port = parts.port
    default = {"http": 80, "https": 443, "ws": 80, "wss": 443}.get(parts.scheme)
    value = host if port in (None, default) else f"{host}:{port}"
    if not _AUTHORITY.match(value):
        raise ValueError(f"Unsupported host {value!r}")
    return value


def _sql_literal(value):
    if not _AUTHORITY.match(value):
        raise ValueError(f"Unsupported host {value!r}")
    return "'" + value + "'"


class Mover:
    def __init__(self, root, run, out=print, clock=time.time):
        self.root, self.run, self.out, self.clock = Path(root), run, out, clock
        self.compose = ["docker", "compose", "-f", str(self.root / "compose.yaml")]

    def psql(self, sql):
        return self.run(
            [
                *self.compose,
                "exec",
                "-T",
                "postgres",
                "psql",
                "-U",
                "buzz",
                "-d",
                "buzz",
                "-v",
                "ON_ERROR_STOP=1",
                "-At",
                "-c",
                sql,
            ],
            timeout=60,
        )

    def rename_host(self, old, new):
        """Exactly one active community moves from ``old`` to ``new`` (idempotent).

        One statement that returns only a count: psql adds a command tag
        (``UPDATE 1``) to RETURNING output, which must not be mistaken for rows.
        """
        rows = self.psql(
            "SELECT host FROM communities WHERE deletion_state = 'active' AND lower(host) IN ("
            f"lower({_sql_literal(old)}), lower({_sql_literal(new)}))"
        ).split()
        if rows == [new]:
            return False
        if rows != [old]:
            raise ValueError(
                f"Expected exactly one active community at {old}; found {rows or 'none'}"
            )
        changed = self.psql(
            f"WITH moved AS (UPDATE communities SET host = {_sql_literal(new)} "
            f"WHERE deletion_state = 'active' AND lower(host) = lower({_sql_literal(old)}) "
            "RETURNING id) SELECT count(*) FROM moved"
        ).strip()
        if changed != "1":
            raise RuntimeError(f"Community host update touched {changed or 'no'} rows")
        return True

    def restart(self):
        self.run(
            [*self.compose, "up", "-d", "--wait", "--wait-timeout", "300", "relay"],
            timeout=420,
        )
        self.run([*self.compose, "restart", "manager"], timeout=120)
        self.run(
            [
                *self.compose,
                "up",
                "-d",
                "--no-deps",
                "--wait",
                "--wait-timeout",
                "300",
                "manager",
            ],
            timeout=420,
        )


def set_address(root, url, run, render, out=print, clock=time.time):
    root = Path(root)
    config = json.loads((root / "config.json").read_text())
    secrets = json.loads((root / "secrets.json").read_text())
    if config["host_root"] != str(root):
        raise ValueError("Installation was moved; restore its recorded state path")
    new_url = validate_address(url)
    if not config.get("internal_url"):
        raise ValueError(
            "Changing the address needs a separate internal URL for agents "
            "(initialize with --internal-url http://relay:3000)"
        )
    old_url = config["advertised_url"].rstrip("/")
    old, new = authority(old_url), authority(new_url)
    if new_url == old_url:
        out(f"Community address is already {new_url}")
        return
    if new_url.startswith("https://"):
        label = run(
            [
                "docker",
                "image",
                "inspect",
                "--format",
                '{{index .Config.Labels "' + CAPABILITY + '"}}',
                config["images"]["relay"],
            ]
        )
        if label != "1":
            raise ValueError(
                f"An https address needs a Buzz relay image with {CAPABILITY}=1 "
                "(run team-builder upgrade --relay first)"
            )
    mover = Mover(root, run, out, clock)
    backup = root / "upgrades" / f"address-{int(clock())}"
    private_write(backup / "config.json", (root / "config.json").read_bytes())
    private_write(backup / "compose.yaml", (root / "compose.yaml").read_bytes())
    out(f"Backup: {backup}")
    try:
        mover.rename_host(old, new)
        updated = dict(config, advertised_url=new_url)
        private_write(root / "config.json", updated)
        private_write(root / "compose.yaml", render(updated, secrets).encode())
        out(f"Community host {old} -> {new}; restarting the relay and manager…")
        mover.restart()
    except Exception:
        out("Failed; restoring the previous address")
        private_write(root / "config.json", (backup / "config.json").read_bytes())
        private_write(root / "compose.yaml", (backup / "compose.yaml").read_bytes())
        # Whatever the failure, put the host back if it moved (no-op otherwise).
        mover.rename_host(new, old)
        mover.restart()
        raise
    out(
        f"Community address is now {new_url}. Clients join it there; agents keep {config['internal_url']}."
    )


def command(args):
    from .cli import run
    from .compose import render

    root = Path(args.state_dir).expanduser().resolve()
    if not (root / "config.json").is_file():
        raise ValueError("Installation not found")
    if args.address_command == "status":
        config = json.loads((root / "config.json").read_text())
        print(f"Community address: {config['advertised_url']}")
        print(
            f"Agent (internal) URL: {config.get('internal_url') or config['advertised_url']}"
        )
        return
    with (root / "init.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        set_address(root, args.url, run, render)
