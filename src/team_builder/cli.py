import argparse
import fcntl
import getpass
import hashlib
import ipaddress
import json
import os
import platform
import secrets
import subprocess
import sys
import tempfile
import uuid
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit

from .buzz import Buzz, policy
from .compose import render
from .nostr import attestation, key, parse_key, public
from .storage import private_write

INFRA_IMAGES = {
    "postgres": "postgres@sha256:18cfe3ef5e6815560c98237d6216d1e5119702fb0f3894c8785dd58b8bbe5d73",
    "redis": "redis@sha256:ff02b58f971e7d7d156a1267e283fcbbeee91773b6aa36c49dac28ecfe28eadf",
    "minio": "ghcr.io/tengso/triflection-team-builder/buzz@sha256:52dfd5c0bbd38d3219f2058c7af216d9f9a27a994b7b5baad09bbd38866015ff",
    "mc": "ghcr.io/tengso/triflection-team-builder/buzz@sha256:bdfae21c72b19fae5a005c56dddba25a873d75fac3dda60f55aea7e417382cbe",
}
PUBLISHED_IMAGES = json.loads(
    files("team_builder").joinpath("resources/images.json").read_text()
)


def run(args, **kwargs):
    result = subprocess.run(args, capture_output=True, text=True, check=False, **kwargs)
    if result.returncode:
        # Docker config/build output may contain credentials; do not echo it.
        raise RuntimeError(
            f"{args[0]} {args[1]} failed (exit {result.returncode}); inspect Docker locally"
        )
    return result.stdout.strip()


def secret_file(path, label):
    """Read a private input file; errors name the file and the problem."""
    if not path:
        return None
    resolved = Path(path).expanduser()
    try:
        value = resolved.read_text().strip()
    except FileNotFoundError:
        raise ValueError(f"{label} file not found: {resolved}") from None
    except IsADirectoryError:
        raise ValueError(f"{label} file is a directory: {resolved}") from None
    except PermissionError:
        raise ValueError(
            f"{label} file is not readable by {getpass.getuser()}: {resolved}"
        ) from None
    except UnicodeDecodeError:
        raise ValueError(f"{label} file is not a text file: {resolved}") from None
    if not value:
        raise ValueError(f"{label} file is empty: {resolved}")
    return value


def describe(exc):
    """A specific, value-free explanation of a failure for the terminal."""
    from pydantic import ValidationError

    if type(exc) in (ValueError, RuntimeError):
        return str(exc)
    if isinstance(exc, ValidationError):
        from .deployment_api import validation_summary

        return "Invalid settings: " + validation_summary(exc)
    if isinstance(exc, json.JSONDecodeError):
        return f"Invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})"
    if isinstance(exc, subprocess.TimeoutExpired):
        command = exc.cmd if isinstance(exc.cmd, (list, tuple)) else [exc.cmd]
        return (
            f"`{' '.join(map(str, command[:3]))}` did not finish within "
            f"{exc.timeout:.0f}s; check that Docker answers (docker info) and retry"
        )
    if isinstance(exc, FileNotFoundError):
        if exc.filename in ("docker", None):
            return "The docker command was not found; install Docker and retry"
        return f"File not found: {exc.filename}"
    if isinstance(exc, PermissionError):
        hint = (
            "; add this user to the docker group (then log in again)"
            if "docker.sock" in str(exc.filename)
            else ""
        )
        return f"Permission denied: {exc.filename}{hint}"
    if isinstance(exc, OSError):
        detail = exc.strerror or type(exc).__name__
        return f"{detail}: {exc.filename}" if exc.filename else detail
    return (
        f"Unexpected {type(exc).__name__}; details are withheld because they may "
        "contain secret values (set TEAM_BUILDER_DEBUG=1 to print them)"
    )


def required(value, label, noninteractive, hidden=False):
    if value:
        return value
    if noninteractive:
        raise ValueError(label + " is required in non-interactive mode")
    value = (getpass.getpass if hidden else input)(label + ": ").strip()
    if not value:
        raise ValueError(label + " cannot be empty")
    return value


def validate_network(endpoint, bind, port, internal_url=None):
    validate_origin(endpoint)
    if not 1 <= port <= 65535:
        raise ValueError("--port must be between 1 and 65535")
    if internal_url:
        validate_origin(internal_url, internal=True)
    url = urlsplit(endpoint)
    if not internal_url and (url.port or 80) != port:
        raise ValueError(
            "The advertised URL port must match --port unless --internal-url is set"
        )
    address = ipaddress.ip_address(bind)
    if address.version != 4 or (address.is_loopback and not internal_url):
        raise ValueError(
            "--bind must be an IPv4 address; loopback requires --internal-url so agents can reach the relay"
        )
    if not internal_url:
        validate_origin(endpoint, internal=True)


def validate_origin(endpoint, *, internal=False):
    url = urlsplit(endpoint)
    if (
        url.scheme != "http"
        or not url.hostname
        or url.username
        or url.password
        or url.path not in ("", "/")
        or url.query
        or url.fragment
        or url.port == 0
    ):
        raise ValueError(
            "Use an http://host:port URL without credentials, path, query, or fragment"
        )
    if internal and url.hostname.lower().rstrip(".") == "localhost":
        raise ValueError(
            "Agents cannot connect to localhost; set --internal-url http://relay:3000 for a client tunnel"
        )
    try:
        advertised = ipaddress.ip_address(url.hostname)
    except ValueError:
        return
    if (
        advertised.version != 4
        or advertised.is_unspecified
        or advertised.is_multicast
        or (internal and advertised.is_loopback)
    ):
        raise ValueError(
            "Use a reachable IPv4 address or hostname; a client loopback URL requires --internal-url http://relay:3000"
        )


def require_internal_relay_image(image):
    marker = run(
        [
            "docker",
            "image",
            "inspect",
            "--format",
            '{{index .Config.Labels "io.team-builder.internal-relay"}}',
            image,
        ]
    )
    if marker != "1":
        raise ValueError(
            "Separate client/internal URLs require updated Buzz and Team Builder runtime images "
            "with io.team-builder.internal-relay=1; supply --buzz-image and --runtime-image"
        )


def require_harness_image(image, name):
    labels = (
        json.loads(
            run(
                [
                    "docker",
                    "image",
                    "inspect",
                    "--format",
                    "{{json .Config.Labels}}",
                    image,
                ]
            )
            or "{}"
        )
        or {}
    )
    if (
        labels.get("io.team-builder.runtime") != "1"
        or labels.get("io.team-builder.harness") != name
        or labels.get("io.team-builder.buzz-acp") != "1"
    ):
        raise ValueError(
            f"Image is not a Team Builder {name} harness image "
            "(requires io.team-builder.runtime=1, io.team-builder.buzz-acp=1 and io.team-builder.harness="
            + name
            + ")"
        )


def resolve_image(reference):
    if not reference:
        raise ValueError("Buzz and Hermes image references are required")
    try:
        return run(["docker", "image", "inspect", "--format", "{{.Id}}", reference])
    except RuntimeError:
        run(["docker", "pull", reference], timeout=900)
        return run(["docker", "image", "inspect", "--format", "{{.Id}}", reference])


def build_runtime(hermes_image):
    # Build a small context from the installed package, so this works from a wheel too.
    import shutil

    base_tag = "team-builder-hermes-base:" + hermes_image.removeprefix("sha256:")[:16]
    run(["docker", "tag", hermes_image, base_tag])

    with tempfile.TemporaryDirectory(prefix="team-builder-build-") as temp:
        root = Path(temp)
        run(
            [
                sys.executable,
                "-m",
                "pip",
                "download",
                "--only-binary=:all:",
                "--dest",
                str(root / "wheelhouse"),
                "pip",
                "setuptools",
                "wheel",
                "httpx>=0.27,<1",
                "coincurve>=20,<22",
                "PyYAML>=6,<7",
                "bech32>=1.2,<2",
                "mcp>=1.10,<2",
            ],
            timeout=600,
        )
        package = Path(str(files("team_builder")))
        shutil.copytree(
            package,
            root / "src/team_builder",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        (root / "pyproject.toml").write_text("""[build-system]
requires=["setuptools>=69"]
build-backend="setuptools.build_meta"
[project]
name="buzz-team-builder"
version="0.1.0"
requires-python=">=3.12"
dependencies=["httpx>=0.27,<1","coincurve>=20,<22","PyYAML>=6,<7","bech32>=1.2,<2","mcp>=1.10,<2"]
[project.scripts]
team-builder-manager="team_builder.server:main"
team-builder-mcp="team_builder.mcp:main"
team-builder-worker="team_builder.worker:main"
[tool.setuptools.packages.find]
where=["src"]
[tool.setuptools.package-data]
team_builder=["resources/*"]
""")
        digest = hashlib.sha256()
        for path in sorted(root.rglob("*")):
            if path.is_file():
                digest.update(path.read_bytes())
        tag = "team-builder-runtime:" + digest.hexdigest()[:16]
        run(
            [
                "docker",
                "build",
                "--build-arg",
                "HERMES_IMAGE=" + base_tag,
                "-f",
                str(root / "src/team_builder/resources/Dockerfile"),
                "-t",
                tag,
                str(root),
            ],
            timeout=1200,
        )
        return resolve_image(tag)


def image_label(image, name):
    return run(
        [
            "docker",
            "image",
            "inspect",
            "--format",
            '{{index .Config.Labels "io.team-builder.' + name + '"}}',
            image,
        ]
    )


def require_buzz_acp(image):
    if image_label(image, "buzz-acp") != "1":
        raise ValueError(
            "Agents run through buzz-acp since 0.7.0; this runtime image predates it "
            "(requires io.team-builder.buzz-acp=1). Use a 0.7.0 or newer runtime image."
        )


def prepare_runtime(image, custom_base=False):
    if custom_base:
        runtime = build_runtime(image)
    else:
        if image_label(image, "runtime") != "1":
            raise ValueError(
                "The runtime image does not contain Team Builder; use --hermes-image for an unbundled Hermes base"
            )
        runtime = image
    require_buzz_acp(runtime)
    return runtime


def init(args):
    if platform.system() != "Linux":
        raise ValueError(
            "Runtime setup supports Linux only; run this command on your Linux host"
        )
    run(["docker", "compose", "version"], timeout=10)
    root = Path(args.state_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(root, 0o700)
    with (root / "init.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        initialize(root, args)


def initialize(root, args):
    if (root / "config.json").exists():
        config = json.loads((root / "config.json").read_text())
        stored = json.loads((root / "secrets.json").read_text())
        if config["host_root"] != str(root):
            raise ValueError(
                "Installation was moved; restore it to its recorded state directory"
            )
        for flag, field in (
            ("name", "name"),
            ("advertised_url", "advertised_url"),
            ("model", "model"),
            ("internal_url", "internal_url"),
        ):
            value = getattr(args, flag, None)
            saved = config.get(field)
            if field.endswith("_url") and value:
                value, saved = value.rstrip("/"), (saved or "").rstrip("/")
            if value and value != saved:
                raise ValueError(
                    "Existing installation settings differ; use a separate state directory"
                )
        owner_secret = None
    else:
        name = required(args.name, "Community name", args.non_interactive)
        endpoint = required(
            args.advertised_url,
            "Advertised URL, e.g. http://ubuntu.orb.local:3100",
            args.non_interactive,
        )
        internal_url = getattr(args, "internal_url", None)
        validate_network(endpoint, args.bind, args.port, internal_url)
        model = required(args.model, "Default model", args.non_interactive)
        supplied = secret_file(args.owner_key_file, "Owner key")
        owner_secret = parse_key(
            required(
                supplied,
                "Owner private key (used once, never saved)",
                args.non_interactive,
                True,
            )
        )
        provider_key = secret_file(
            args.provider_key_file, "Provider key"
        ) or os.environ.get("TEAM_BUILDER_PROVIDER_KEY")
        provider_key = required(
            provider_key, "Model provider API key", args.non_interactive, True
        )
        images = {
            **INFRA_IMAGES,
            "mc": args.mc_image,
            "relay": required(
                args.buzz_image, "Buzz relay image", args.non_interactive
            ),
            "hermes": args.hermes_image
            or args.runtime_image
            or PUBLISHED_IMAGES["hermes"],
        }
        print("Pulling and verifying the shared Buzz and Hermes images…", flush=True)
        images = {name: resolve_image(image) for name, image in images.items()}
        runtime_image = prepare_runtime(
            images["hermes"], custom_base=bool(args.hermes_image)
        )
        pull = {
            item
            for item in (getattr(args, "pull_harnesses", None) or "").split(",")
            if item
        }
        unknown = pull - {"pi", "codex", "devin", "opencode", "agy", "auggie", "grok"}
        if unknown:
            raise ValueError(
                "--pull-harnesses accepts only pi, codex, devin, opencode, agy, auggie, grok: "
                + ",".join(unknown)
            )
        for harness in ("pi", "codex", "devin", "opencode", "agy", "auggie", "grok"):
            reference = getattr(args, harness + "_image", None) or PUBLISHED_IMAGES.get(
                harness
            )
            if harness in pull:
                if not reference:
                    raise ValueError(
                        f"No {harness} image configured or published; supply --{harness}-image"
                    )
                resolved = resolve_image(reference)
                require_harness_image(resolved, harness)
                images[harness] = resolved
            elif reference:
                # Harness images are resolved lazily on first agent start.
                images[harness] = reference
        if internal_url:
            require_internal_relay_image(images["relay"])
            require_internal_relay_image(runtime_image)
        identifier = str(uuid.uuid4())
        stored = {
            **{k: key() for k in ("admin", "coa", "relay")},
            **{
                k: secrets.token_hex(32)
                for k in ("database", "redis", "s3", "hmac", "token")
            },
            "provider_key": provider_key,
        }
        config = {
            "schema": 1,
            "id": identifier,
            "project": "tb-" + identifier[:12],
            "name": name,
            "owner": public(owner_secret),
            "relay": public(stored["relay"]),
            "coa_auth": attestation(owner_secret, public(stored["coa"])),
            "office": str(uuid.uuid5(uuid.UUID(identifier), "channel/office")),
            "host_root": str(root),
            "advertised_url": endpoint.rstrip("/"),
            "bind": args.bind,
            "port": args.port,
            "provider": args.provider,
            "model": model,
            "base_url": args.base_url,
            "images": images,
            "runtime_image": runtime_image,
        }
        if internal_url:
            config["internal_url"] = internal_url.rstrip("/")
        # Secrets are written first: config.json is the durable commit marker for an installation.
        private_write(root / "secrets.json", stored)
        private_write(root / "config.json", config)
    if config.get("internal_url"):
        validate_network(
            config["advertised_url"],
            config["bind"],
            config["port"],
            config["internal_url"],
        )
        require_internal_relay_image(config["images"]["relay"])
        require_internal_relay_image(
            config.get("manager_image", config["runtime_image"])
        )
        require_internal_relay_image(config["runtime_image"])
    private_write(root / "compose.yaml", render(config, stored).encode())
    compose = ["docker", "compose", "-f", str(root / "compose.yaml")]
    print("Starting isolated Buzz services…", flush=True)
    from .lifecycle import Installation

    Installation(root).compose_up("relay", wait=240)
    run(
        [
            *compose,
            "exec",
            "-T",
            "relay",
            "/usr/local/bin/buzz-admin",
            "add-member",
            "--pubkey",
            public(stored["admin"]),
            "--role",
            "admin",
        ],
        timeout=30,
    )
    host = "127.0.0.1" if config["bind"] == "0.0.0.0" else config["bind"]
    origin = f"http://{host}:{config['port']}"
    admin = Buzz(
        origin,
        stored["admin"],
        config["relay"],
        canonical_origin=config["advertised_url"],
    )
    registration = admin.head(30177, config["owner"], public(stored["coa"]))
    if not registration:
        if owner_secret is None:
            supplied = secret_file(args.owner_key_file, "Owner key")
            owner_secret = parse_key(
                required(
                    supplied,
                    "Owner key to finish interrupted COA authorization",
                    args.non_interactive,
                    True,
                )
            )
        if public(owner_secret) != config["owner"]:
            raise ValueError("Owner key does not match this installation")
        owner = Buzz(
            origin,
            owner_secret,
            config["relay"],
            canonical_origin=config["advertised_url"],
        )
        owner.replace(30177, [["d", public(stored["coa"])]], policy("Chief of Agents"))
        from .attestation import DEFAULT_POOL_SIZE, mint_pool, read_pool, write_pool

        if not read_pool(root):
            write_pool(root, mint_pool(owner, owner_secret, DEFAULT_POOL_SIZE))
        del owner
    elif registration["content"] != policy("Chief of Agents"):
        raise ValueError("COA registration differs from the expected bootstrap policy")
    elif owner_secret is not None:
        from .attestation import DEFAULT_POOL_SIZE, mint_pool, read_pool, write_pool

        if not read_pool(root):
            owner = Buzz(
                origin,
                owner_secret,
                config["relay"],
                canonical_origin=config["advertised_url"],
            )
            write_pool(root, mint_pool(owner, owner_secret, DEFAULT_POOL_SIZE))
            del owner
    owner_secret = None
    print("Starting Chief of Agents and verifying gateway connectivity…", flush=True)
    Installation(root).compose_up("manager", wait=300)
    office = admin.channel(config["office"])
    profile = admin.head(0, public(stored["coa"]))
    if (
        not office
        or config["owner"] not in office["roles"]
        or public(stored["coa"]) not in office["roles"]
        or not profile
        or config["coa_auth"] not in profile["tags"]
    ):
        raise RuntimeError("COA profile or office membership failed final readback")
    print(
        f"Ready: {config['name']} at {config['advertised_url']}\nOpen Office Of COA and describe the team you want.\nState: {root}\nMaintenance: docker compose -f {root / 'compose.yaml'} logs manager"
    )


STATE_DEFAULT = os.environ.get(
    "TEAM_BUILDER_STATE_DIR", "~/.local/state/team-builder/default"
)
LIFECYCLE = (
    ("status", "Show the team's services, agents, apps and attached databases"),
    ("start", "Start a stopped team (services, agents and apps)"),
    ("stop", "Stop the team; containers, data and state are kept"),
    ("backup", "Archive state, community database and volumes"),
    ("restore", "Recreate a removed team from a backup directory"),
    ("remove", "Delete the team: containers, networks, volumes and state"),
    ("logs", "Show logs of a core service, agent or app container"),
    ("agent", "List, start, stop or restart an agent container"),
    ("doctor", "Read-only health check of Docker, disk, services and agents"),
    ("prune", "Remove leftover probe containers and unused Team Builder images"),
    ("export-credentials", "Write deployment credentials to a private file"),
    ("import-credentials", "Store exported deployment credentials in this team"),
)


def lifecycle_command(args):
    from .lifecycle import Installation, restore

    if args.command == "restore":
        restore(
            args.backup_dir, None if args.state_dir == STATE_DEFAULT else args.state_dir
        )
        return
    team = Installation(args.state_dir)
    if args.command == "status":
        team.status()
    elif args.command == "start":
        team.start()
    elif args.command == "stop":
        team.stop(keep_apps=args.keep_apps)
    elif args.command == "backup":
        team.backup(args.output, keep=args.keep)
    elif args.command == "logs":
        raise SystemExit(team.logs(args.target, args.follow, args.tail, args.since))
    elif args.command == "agent":
        if args.action == "attest":
            from .attestation import attest_command

            attest_command(
                args.state_dir,
                args.id,
                all_agents=getattr(args, "all", False),
                pool=getattr(args, "pool", None),
                owner_key_file=getattr(args, "owner_key_file", None),
                request_id=getattr(args, "request_id", None),
                non_interactive=getattr(args, "non_interactive", False),
            )
            return
        if args.action != "list" and not args.id:
            raise ValueError("Name the agent, e.g. team-builder agent restart cody")
        team.agent(args.action, args.id)
    elif args.command == "doctor":
        if any(level == "FAIL" for level, _, _ in team.doctor()):
            raise SystemExit(1)
    elif args.command == "prune":
        team.prune(
            args.dry_run,
            confirm=(lambda prompt: True)
            if args.yes
            else (lambda prompt: input(prompt).strip().lower() in ("y", "yes")),
        )
    elif args.command == "export-credentials":
        team.export_credentials(args.output)
    elif args.command == "import-credentials":
        if team.import_credentials(args.file, rotate=args.rotate)["failed"]:
            raise SystemExit(1)
    else:
        team.status()
        if not args.yes:
            answer = input(
                f"This deletes {team.project} permanently: agents, deployed apps, "
                "community history and state. External databases are kept but "
                f"disconnected. Type {team.project} to continue: "
            )
            if answer.strip() != team.project:
                raise ValueError("Removal cancelled")
        if not args.no_backup:
            team.backup(args.output)
        team.remove()


def operator_request(root, route, module, label, operation, request_id=None):
    request_id = str(uuid.UUID(request_id)) if request_id else str(uuid.uuid4())
    print(f"Applying {label}. Retry request ID: {request_id}", flush=True)
    # The existing manager's HTTP listener owns serialization. Only the
    # local Docker operator can obtain this separate authentication.
    script = f"""import json,sys,httpx
from pathlib import Path
from team_builder.{module} import operator_token
secrets=json.loads(Path('/state/secrets.json').read_text())
with httpx.Client(trust_env=False,timeout=900) as client:
    result=client.post('http://127.0.0.1:8088/operator/{route}',headers={{'Authorization':'Bearer '+operator_token(secrets)}},json=json.load(sys.stdin))
    if result.status_code != 200:
        raise SystemExit('{label} failed; inspect manager status and retry the same request ID')
    print(json.dumps(result.json()))
"""
    output = run(
        [
            "docker",
            "compose",
            "-f",
            str(root / "compose.yaml"),
            "exec",
            "-T",
            "manager",
            "/opt/hermes/.venv/bin/python",
            "-c",
            script,
        ],
        input=json.dumps({"operation": operation, "request_id": request_id}),
        timeout=920,
    )
    print(output)


def parser():
    parser = argparse.ArgumentParser(
        description="Bootstrap a Buzz community managed by Chief of Agents"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    from .deployment_cli import configure_parser

    configure_parser(sub)
    sync = sub.add_parser(
        "release-sync", help="Import verified CI releases without deploying"
    )
    sync.add_argument("config_file")
    sync.add_argument("--state-dir", default="~/.local/state/team-builder/default")
    dashboard = sub.add_parser(
        "dashboard", help="Configure the Mission Control owner dashboard"
    )
    dashboard_sub = dashboard.add_subparsers(dest="dashboard_command", required=True)
    for action in ("enable", "status", "disable", "rotate-key"):
        item = dashboard_sub.add_parser(action)
        item.add_argument(
            "--state-dir",
            default=os.environ.get(
                "TEAM_BUILDER_STATE_DIR", "~/.local/state/team-builder/default"
            ),
        )
        if action == "enable":
            item.add_argument("--bind")
            item.add_argument("--port", type=int)
        if action in ("enable", "rotate-key"):
            item.add_argument(
                "--key-output",
                help="Write the one-time key to a new private file instead of stdout",
            )
    address = sub.add_parser(
        "address", help="Show or change the community's client-facing address"
    )
    address_sub = address.add_subparsers(dest="address_command", required=True)
    for action in ("status", "set"):
        item = address_sub.add_parser(action)
        item.add_argument(
            "--state-dir",
            default=os.environ.get(
                "TEAM_BUILDER_STATE_DIR", "~/.local/state/team-builder/default"
            ),
        )
        if action == "set":
            item.add_argument(
                "--url", required=True, help="e.g. https://team.example.com"
            )
    proxy = sub.add_parser("proxy", help="Configure HTTP egress proxy for agents")
    proxy_sub = proxy.add_subparsers(dest="proxy_command", required=True)
    for action in ("set", "status", "disable"):
        item = proxy_sub.add_parser(action)
        item.add_argument(
            "--state-dir",
            default=os.environ.get(
                "TEAM_BUILDER_STATE_DIR", "~/.local/state/team-builder/default"
            ),
        )
        if action == "set":
            item.add_argument("--url", required=True)
    state_default = STATE_DEFAULT
    for name, text in LIFECYCLE:
        item = sub.add_parser(name, help=text)
        item.add_argument("--state-dir", default=state_default)
        if name == "stop":
            item.add_argument(
                "--keep-apps",
                action="store_true",
                help="Leave deployed application containers running",
            )
        if name in ("backup", "remove"):
            item.add_argument(
                "--output",
                help="Backup directory (default: <state parent>/backups)",
            )
        if name == "backup":
            item.add_argument(
                "--keep",
                type=int,
                help="Afterwards delete all but the newest N backups of this team",
            )
        if name == "restore":
            item.add_argument("backup_dir", help="Directory written by backup")
        if name == "remove":
            item.add_argument(
                "--no-backup",
                action="store_true",
                help="Skip the backup taken before removal",
            )
        if name in ("remove", "prune"):
            item.add_argument(
                "--yes", action="store_true", help="Do not ask for confirmation"
            )
        if name == "prune":
            item.add_argument(
                "--dry-run", action="store_true", help="Only list what would go"
            )
        if name == "logs":
            item.add_argument(
                "target",
                nargs="?",
                help="Service (manager, relay, ...), agent ID or container name",
            )
            item.add_argument("-f", "--follow", action="store_true")
            item.add_argument("--tail", type=int, default=200)
            item.add_argument("--since", help="e.g. 10m, 2h or 2026-10-11T08:00")
        if name == "agent":
            item.add_argument(
                "action", choices=("list", "start", "stop", "restart", "attest")
            )
            item.add_argument("id", nargs="?", help="Agent ID, e.g. cody")
            item.add_argument(
                "--all",
                action="store_true",
                help="With attest: sign direct owner attestation for every non-archived agent and top up the pre-attested pool",
            )
            item.add_argument(
                "--pool",
                type=int,
                default=None,
                help="With attest: pre-attest N worker identities so future agents enable relay-observer by default",
            )
            item.add_argument(
                "--owner-key-file",
                default=os.environ.get("TEAM_BUILDER_OWNER_KEY_FILE"),
                help="With attest: private file containing the human owner Nostr key",
            )
            item.add_argument(
                "--request-id",
                default=None,
                help="With attest: reuse this UUID when retrying an interrupted request",
            )
            item.add_argument(
                "--non-interactive",
                action="store_true",
                help="With attest: fail instead of prompting when --owner-key-file is omitted",
            )
        if name == "export-credentials":
            item.add_argument("--output", required=True, help="New private file")
        if name == "import-credentials":
            item.add_argument("file", help="File written by export-credentials")
            item.add_argument(
                "--rotate",
                action="store_true",
                help="Replace credentials that already exist with different values",
            )
    upgrade = sub.add_parser(
        "upgrade", help="Update the runtime while preserving community state"
    )
    upgrade.add_argument(
        "--state-dir",
        default=os.environ.get(
            "TEAM_BUILDER_STATE_DIR", "~/.local/state/team-builder/default"
        ),
    )
    upgrade.add_argument(
        "--manager-only",
        action="store_true",
        help="Update management without replacing worker containers",
    )
    upgrade.add_argument("--runtime-image", default=None)
    upgrade.add_argument(
        "--harness",
        choices=("pi", "codex", "devin", "opencode", "agy", "auggie", "grok"),
        help="Install a harness image instead of updating the Hermes runtime",
    )
    upgrade.add_argument(
        "--image", help="Image reference for --harness (required with --harness)"
    )
    upgrade.add_argument(
        "--relay",
        action="store_true",
        help="Update only the Buzz relay to this release's published image "
        "(restarts the relay; agents reconnect)",
    )
    credential = sub.add_parser(
        "credential", help="Store a named model provider credential"
    )
    credential.add_argument("id")
    credential.add_argument(
        "--state-dir",
        default=os.environ.get(
            "TEAM_BUILDER_STATE_DIR", "~/.local/state/team-builder/default"
        ),
    )
    credential.add_argument("--key-file")
    github_credential = sub.add_parser(
        "github-credential",
        help="Store a named GitHub token without sending it to Buzz",
    )
    github_credential.add_argument("id")
    source = github_credential.add_mutually_exclusive_group()
    source.add_argument("--key-file")
    source.add_argument(
        "--env-file", help="Read only GITHUB_TOKEN from this dotenv file"
    )
    github_access = sub.add_parser(
        "github-access", help="Grant or revoke one agent's named GitHub credential"
    )
    github_access.add_argument("agent")
    access = github_access.add_mutually_exclusive_group(required=True)
    access.add_argument("--credential")
    access.add_argument("--revoke", action="store_true")
    github_access.add_argument(
        "--request-id",
        default=None,
        help="Reuse this UUID when retrying an interrupted request",
    )
    harness_credential = sub.add_parser(
        "harness-credential",
        help="Switch one devin, auggie or grok agent to another stored credential",
    )
    harness_credential.add_argument("agent")
    harness_credential.add_argument(
        "--credential", required=True, help="Name stored with team-builder credential"
    )
    harness_credential.add_argument(
        "--request-id",
        default=None,
        help="Reuse this UUID when retrying an interrupted request",
    )
    for command in (github_credential, github_access, harness_credential):
        command.add_argument(
            "--state-dir",
            default=os.environ.get(
                "TEAM_BUILDER_STATE_DIR", "~/.local/state/team-builder/default"
            ),
        )
    command = sub.add_parser("init")
    defaults = {
        "state-dir": "~/.local/state/team-builder/default",
        "bind": "0.0.0.0",
        "provider": "openrouter",
        "mc-image": INFRA_IMAGES["mc"],
        "buzz-image": PUBLISHED_IMAGES["buzz"],
    }
    for name in (
        "state-dir",
        "name",
        "advertised-url",
        "internal-url",
        "bind",
        "provider",
        "model",
        "base-url",
        "owner-key-file",
        "provider-key-file",
        "buzz-image",
        "hermes-image",
        "runtime-image",
        "pi-image",
        "codex-image",
        "devin-image",
        "opencode-image",
        "agy-image",
        "auggie-image",
        "grok-image",
        "pull-harnesses",
        "mc-image",
    ):
        command.add_argument(
            "--" + name,
            help={
                "advertised-url": "Client-facing community URL, including a localhost tunnel URL",
                "internal-url": "Agent connection URL, normally http://relay:3000; enables separate client/server ports",
            }.get(name),
            default=os.environ.get(
                "TEAM_BUILDER_" + name.upper().replace("-", "_"), defaults.get(name)
            ),
        )
    command.add_argument(
        "--port", type=int, default=int(os.environ.get("TEAM_BUILDER_PORT", "3100"))
    )
    command.add_argument("--non-interactive", action="store_true")
    command.add_argument(
        "--dashboard",
        action="store_true",
        help="Enable the Mission Control owner dashboard after setup",
    )
    return parser


def main():
    args = parser().parse_args()
    if args.command == "release-sync":
        from .release_sync import command

        command(args)
        return
    if args.command == "deployment":
        from .deployment_cli import command

        try:
            command(args)
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            message = (
                str(exc)
                if type(exc) in (ValueError, RuntimeError)
                else f"Deployment request failed ({type(exc).__name__})"
            )
            print("Error: " + message, file=sys.stderr)
            raise SystemExit(1) from None
        return
    try:
        if args.command in {name for name, _ in LIFECYCLE}:
            lifecycle_command(args)
            return
        if args.command == "proxy":
            from .proxy import command

            command(args)
            return
        if args.command == "address":
            from .address import command

            command(args)
            return
        if args.command == "dashboard":
            from .dashboard_access import command

            command(args)
            return
        if args.command == "upgrade":
            from .upgrade import upgrade

            upgrade(
                args.state_dir,
                args.runtime_image,
                manager_only=args.manager_only,
                harness=args.harness,
                harness_image=args.image,
                relay=args.relay,
            )
            return
        if args.command in ("github-credential", "github-access"):
            from .github_access import read_token, store
            from .models import ConfigureGitHubAccess

            root = Path(args.state_dir).expanduser().resolve()
            if not (root / "config.json").is_file():
                raise ValueError(
                    "Initialize this installation before adding credentials"
                )
            if args.command == "github-credential":
                store(root, args.id, read_token(args.key_file, args.env_file))
                print(
                    f"GitHub credential {args.id} stored. Assign it by name through COA or team-builder github-access."
                )
                return
            operation = ConfigureGitHubAccess(
                action="configure_github_access",
                agent=args.agent,
                credential=args.credential,
            ).model_dump(exclude_none=True)
            operator_request(
                root,
                "github-access",
                "github_access",
                "GitHub access",
                operation,
                args.request_id,
            )
            return
        if args.command == "harness-credential":
            from .models import ConfigureHarnessCredential

            root = Path(args.state_dir).expanduser().resolve()
            if not (root / "config.json").is_file():
                raise ValueError("Installation not found")
            operation = ConfigureHarnessCredential(
                action="configure_harness_credential",
                agent=args.agent,
                credential=args.credential,
            ).model_dump()
            operator_request(
                root,
                "harness-credential",
                "credentials",
                "Harness credential change",
                operation,
                args.request_id,
            )
            return
        if args.command == "credential":
            from .credentials import store_credential

            root = Path(args.state_dir).expanduser().resolve()
            if not (root / "config.json").is_file():
                raise ValueError(
                    "Initialize this installation before adding credentials"
                )
            api_key = (
                secret_file(args.key_file, "API key")
                or getpass.getpass("Model provider API key: ").strip()
            )
            store_credential(root, args.id, api_key)
            print(
                f"Credential {args.id} stored. Ask COA to configure the provider using this name."
            )
            return
        if args.hermes_image and args.runtime_image:
            raise ValueError(
                "Choose either --runtime-image or --hermes-image, not both"
            )
        if not 1 <= args.port <= 65535:
            raise ValueError("Port must be between 1 and 65535")
        if args.provider not in ("openrouter", "openai", "custom") or (
            args.provider == "custom" and not args.base_url
        ):
            raise ValueError(
                "Provider must be openrouter, openai, or custom (with --base-url)"
            )
        if args.base_url and args.provider != "custom":
            raise ValueError("Use --provider custom when supplying --base-url")
        # Check input files before any prompt, so a typo doesn't waste the owner key.
        secret_file(args.provider_key_file, "Provider key")
        secret_file(args.owner_key_file, "Owner key")
        init(args)
        if getattr(args, "dashboard", False):
            from .dashboard_access import command

            command(
                argparse.Namespace(
                    state_dir=args.state_dir,
                    dashboard_command="enable",
                    bind=None,
                    port=None,
                    key_output=None,
                )
            )
        elif not args.non_interactive:
            print(
                "Optional: enable the Mission Control owner dashboard with team-builder dashboard enable --state-dir "
                + args.state_dir
            )
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        if os.environ.get("TEAM_BUILDER_DEBUG") == "1":
            import traceback

            traceback.print_exc()
        message = "Error: " + describe(exc)
        if args.command == "init":
            message += (
                "\nNothing was lost: fix the problem and rerun the same init command."
            )
        print(message, file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
