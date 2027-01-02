"""Upgrade only the management/agent runtime, preserving community data."""

import fcntl
import json
import platform
import uuid
from pathlib import Path

import yaml

from .storage import private_write


def _published_image(current, published):
    """True when ``current`` came from the repository ``published`` is released in.

    Operator-supplied images (local builds, other registries) are left alone.
    """
    from .cli import run
    from .lifecycle import repository

    target = repository(published)
    if not current.startswith("sha256:"):
        return repository(current) == target
    try:
        digests = json.loads(
            run(
                [
                    "docker",
                    "image",
                    "inspect",
                    "--format",
                    "{{json .RepoDigests}}",
                    current,
                ]
            )
            or "null"
        )
    except RuntimeError:
        return False
    return any(repository(d) == target for d in digests or [])


def _refresh_pulled(name, published):
    from .cli import require_harness_image, resolve_image

    resolved = resolve_image(published)
    require_harness_image(resolved, name)
    return resolved


def upgrade(
    state_dir,
    image=None,
    *,
    manager_only=False,
    harness=None,
    harness_image=None,
    relay=False,
):
    from .cli import (
        PUBLISHED_IMAGES,
        prepare_runtime,
        require_buzz_acp,
        require_harness_image,
        require_internal_relay_image,
        resolve_image,
        run,
    )

    if platform.system() != "Linux":
        raise ValueError("Run upgrades on the Linux host of the installation")
    if relay and (harness or manager_only or image):
        raise ValueError(
            "--relay cannot be combined with --harness, --manager-only or --runtime-image"
        )
    if harness:
        if manager_only or image:
            raise ValueError(
                "--harness cannot be combined with --manager-only or --runtime-image"
            )
        if not harness_image:
            raise ValueError("--image is required with --harness")
    root = Path(state_dir).expanduser().resolve()
    if not (root / "config.json").is_file():
        raise ValueError("Installation not found")
    with (root / "init.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        config = json.loads((root / "config.json").read_text())
        if config["host_root"] != str(root):
            raise ValueError("Installation was moved; restore its recorded state path")
        if relay:
            resolved = resolve_image(PUBLISHED_IMAGES["buzz"])
            if config.get("internal_url"):
                require_internal_relay_image(resolved)
        elif harness:
            resolved = resolve_image(harness_image)
            require_harness_image(resolved, harness)
        else:
            runtime = prepare_runtime(
                resolve_image(image or PUBLISHED_IMAGES["hermes"])
            )
        compose_path = root / "compose.yaml"
        document = yaml.safe_load(compose_path.read_text())
        backup = root / "upgrades" / str(uuid.uuid4())
        private_write(backup / "config.json", (root / "config.json").read_bytes())
        private_write(backup / "compose.yaml", compose_path.read_bytes())
        if relay:
            if config["images"].get("relay") == resolved:
                print("The relay already runs this release's Buzz image.")
                return
            config["images"]["relay"] = resolved
            document["services"]["relay"]["image"] = resolved
            private_write(root / "config.json", config)
            private_write(compose_path, yaml.safe_dump(document).encode())
            print(
                f"Restarting the relay on the new Buzz image. Previous configuration: {backup}",
                flush=True,
            )
            compose = ["docker", "compose", "-f", str(compose_path)]
            run(
                [
                    *compose,
                    "up",
                    "-d",
                    "--no-deps",
                    "--wait",
                    "--wait-timeout",
                    "300",
                    "relay",
                ],
                timeout=420,
            )
            print("Relay updated; agents and the manager reconnect on their own.")
            return
        if harness:
            config.setdefault("images", {})[harness] = resolved
            private_write(root / "config.json", config)
            print(
                f"Installed {harness} harness image; restarting the manager. Previous configuration: {backup}",
                flush=True,
            )
            compose = ["docker", "compose", "-f", str(compose_path)]
            run([*compose, "restart", "manager"], timeout=120)
            run(
                [
                    *compose,
                    "up",
                    "-d",
                    "--no-deps",
                    "--wait",
                    "--wait-timeout",
                    "300",
                    "manager",
                ],
                timeout=360,
            )
            print(
                f"{harness} harness image updated; the manager recreates running {harness} agents "
                "from it as it starts. Ask COA to start agents that are not running."
            )
            return
        if manager_only:
            try:
                require_buzz_acp(config["runtime_image"])
            except ValueError:
                raise ValueError(
                    "Workers still run a pre-0.7.0 runtime that cannot load buzz-acp "
                    "bundles; run a full upgrade without --manager-only"
                ) from None
            config["manager_image"] = runtime
        else:
            config["runtime_image"] = runtime
            config.pop("manager_image", None)
            config["images"]["hermes"] = runtime
            for name in ("pi", "codex", "devin", "opencode", "agy", "auggie", "grok"):
                published = PUBLISHED_IMAGES.get(name)
                if not published:
                    continue
                current = config["images"].get(name)
                if not current:
                    # Harness images are resolved lazily on first agent start.
                    config["images"][name] = published
                elif current != published and _published_image(current, published):
                    # A pulled image stays pulled; a reference stays lazy.
                    config["images"][name] = (
                        _refresh_pulled(name, published)
                        if current.startswith("sha256:")
                        else published
                    )
                    print(f"Updating {name} agents to this release's image.")
        document["services"]["manager"]["image"] = runtime
        private_write(root / "config.json", config)
        private_write(compose_path, yaml.safe_dump(document).encode())
        print(
            f"Starting updated management runtime. Previous configuration: {backup}",
            flush=True,
        )
        run(
            [
                "docker",
                "compose",
                "-f",
                str(compose_path),
                "up",
                "-d",
                "--no-deps",
                "--wait",
                "--wait-timeout",
                "300",
                "manager",
            ],
            timeout=360,
        )
        print(
            "Management upgrade complete; worker containers retained."
            if manager_only
            else "Upgrade complete. Running agents are updated; stopped and archived agents remain stopped."
        )
