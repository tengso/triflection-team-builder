"""Single-container worker process: verify the bundle, then run buzz-acp."""

import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from .runtime import HARNESSES
from .storage import private_write
from .worker_config import applied_marker, install_skills, verify_bundle

LOG_TAIL = 40
CONNECTING = "connecting"
CONNECTED = "connected"
RECONNECTING = "reconnecting"
CONNECT_MARKERS = (
    "connected to relay at",
    "presence set to online",
    "relay reconnected to",
    "reconnect succeeded",
)
RECONNECT_MARKERS = (
    "relay event stream ended",
    "relay connection lost",
    "requesting reconnect",
    "triggering reconnect",
    "connection dead",
)
TURN_START = re.compile(r"turn starting for channel ([0-9a-f-]{36})")
TURN_DELIVERED = re.compile(r"turn delivered Buzz events for channel ([0-9a-f-]{36})")
TURN_CANCELLED = re.compile(r"turn cancelled for channel ([0-9a-f-]{36})")
TOOL_CALL = re.compile(r"acp::tool:\s*tool_call:\s*(.+?)\s*\(([a-zA-Z0-9_-]+)\)\s*$")
SECRET_RE = re.compile(
    r"(?i)(?:bearer\s+\S+|(?:gh[pousr]_|github_pat_|sk-)[A-Za-z0-9_-]+|nsec1[a-z0-9]+"
    r"|(?:password|token|secret|api[_-]?key|authorization)\s*[:=]\s*\S+)"
)
LONG_TASK_PROGRESS_NOTE = (
    "\n\nLong-running task progress: for multi-step or multi-minute tasks "
    "(such as PR implementation, PR reviews, or test suites), maintain your "
    "todo/plan checklist as you progress: the worker bridge automatically "
    "mirrors your checklist and active tool calls to your Buzz profile status "
    "(buzz users set-status) and a single live-edited thread progress card "
    "(buzz messages edit). Do not post separate interim status replies in chat "
    "unless asked; you may also edit a previously sent message in place with "
    'buzz messages edit --event <id> --content "$(cat /work/.buzz-reply.md)" when '
    "needed (edit takes the text as an argument; it has no stdin form, so "
    "--content - would replace the message with a literal '-').\n"
)


def harness():
    return os.environ.get("TEAM_BUILDER_HARNESS", "hermes")


def spec():
    return HARNESSES[harness()]


def home_dir():
    return Path(spec()["home"])


def state_dir():
    directory = home_dir() / spec()["state"]
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    return directory


def process_start_time(pid):
    try:
        raw = Path("/proc/" + str(pid) + "/stat").read_text()
        return int(raw.rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def is_human_owner_attested(env):
    owner = env.get("TEAM_BUILDER_OWNER", "")
    raw_tag = env.get("BUZZ_AUTH_TAG", "")
    if not owner or not raw_tag:
        return False
    try:
        tag = json.loads(raw_tag)
    except (ValueError, TypeError):
        return False
    return (
        isinstance(tag, list) and len(tag) >= 4 and tag[0] == "auth" and tag[1] == owner
    )


def sanitize_tool_label(title, kind=""):
    cleaned = SECRET_RE.sub("[redacted]", " ".join(str(title).split()))
    if len(cleaned) > 96:
        cleaned = cleaned[:95] + "…"
    return f"{cleaned} ({kind})" if kind and kind != "unknown" else cleaned


def config(managed):
    values = dict(os.environ)
    # Only the manager may grant community access, never an image-wide flag.
    values.pop("BUZZ_ACP_COMMUNITY_DM_RELAY", None)
    values.pop("BUZZ_ACP_TEAM_OWNER_DM", None)
    values.update(
        {
            key: str(value)
            for key, value in json.loads((managed / "env.json").read_text()).items()
        }
    )
    values["HOME"] = spec()["home"]
    return values


def prepare(managed, env):
    """Write per-harness CLI configuration from the managed bundle."""
    state = state_dir()
    raw_soul = (managed / "SOUL.md").read_text()
    # agy_acp injects its own tailored progress/update_steps instructions.
    effective_soul = (
        raw_soul
        if harness() == "agy" or not raw_soul.strip()
        else (raw_soul + LONG_TASK_PROGRESS_NOTE)
    ).encode()
    private_write(state / "SOUL.md", effective_soul)
    if harness() == "hermes":
        hermes_home = home_dir() / ".hermes"
        hermes_home.mkdir(parents=True, exist_ok=True, mode=0o700)
        private_write(
            hermes_home / "config.yaml", (managed / "config.yaml").read_bytes()
        )
        private_write(hermes_home / "SOUL.md", effective_soul)
        # Hermes loads its .env itself; write only managed values, escaped.
        values = json.loads((managed / "env.json").read_text())
        dotenv = "".join(
            k + "='" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'\n"
            for k, v in values.items()
        )
        private_write(hermes_home / ".env", dotenv.encode())
        env["HERMES_HOME"] = str(hermes_home)
        env["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
        install_skills(hermes_home, managed)
    else:
        from .harness_config import prepare as prepare_cli

        prepare_cli(managed, env, state)


def record(state, session_id, role, tool_name=None):
    with closing(sqlite3.connect(state / "state.db", timeout=30)) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, "
            "session_id TEXT, role TEXT, tool_name TEXT, timestamp TEXT)"
        )
        connection.execute(
            "INSERT INTO messages(session_id, role, tool_name, timestamp) "
            "VALUES (?, ?, ?, datetime('now'))",
            (session_id, role, tool_name),
        )
        connection.commit()


class Gateway:
    """Own the buzz-acp child: mirror its log, publish state, record turns."""

    def __init__(self):
        self.state = state_dir()
        self.buzz = CONNECTING
        self.child = None
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.active_channels = set()
        self.last_channel = None

    def write_state(self):
        with self.lock:
            self.write_state_locked()

    def set_buzz(self, value):
        with self.lock:
            self.buzz = value
            self.write_state_locked()

    def write_state_locked(self):
        writer = self.child.pid if self.child else None
        private_write(
            self.state / "gateway_state.json",
            {
                "gateway_state": "running",
                "pid": os.getpid(),
                "start_time": process_start_time(os.getpid()),
                "updated_at": datetime.now(UTC).isoformat(),
                "active_tasks": len(self.active_channels),
                "platforms": {"buzz": {"state": self.buzz, "writer_pid": writer}},
            },
        )

    def handle_line(self, line):
        sys.stdout.write(line)
        sys.stdout.flush()
        # CONNECT wins: "reconnect succeeded" also contains "reconnect".
        if any(marker in line for marker in CONNECT_MARKERS):
            self.set_buzz(CONNECTED)
        elif any(marker in line for marker in RECONNECT_MARKERS):
            self.set_buzz(RECONNECTING)
        match = TURN_START.search(line)
        if match:
            channel = match.group(1)
            with self.lock:
                self.active_channels.add(channel)
                self.last_channel = channel
                self.write_state_locked()
            try:
                record(self.state, channel, "user")
            except (OSError, sqlite3.Error):
                pass
            return
        match = TURN_DELIVERED.search(line)
        if match:
            channel = match.group(1)
            with self.lock:
                self.active_channels.discard(channel)
                self.write_state_locked()
            try:
                record(self.state, channel, "assistant")
            except (OSError, sqlite3.Error):
                pass
            return
        match = TURN_CANCELLED.search(line)
        if match:
            with self.lock:
                self.active_channels.discard(match.group(1))
                self.write_state_locked()
            return
        match = TOOL_CALL.search(line.rstrip("\r\n"))
        if match:
            label = sanitize_tool_label(match.group(1), match.group(2))
            session = self.last_channel or "acp"
            try:
                record(self.state, session, "tool", tool_name=label)
            except (OSError, sqlite3.Error):
                pass

    def heartbeat(self):
        while not self.stop.wait(15):
            self.write_state()

    def launch(self, argv, env):
        def child_setup():
            os.setsid()
            try:
                import ctypes

                # Die with the worker so supervisor restarts never orphan buzz-acp.
                ctypes.CDLL("libc.so.6").prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
            except (AttributeError, OSError):
                pass

        return subprocess.Popen(
            argv,
            env=env,
            cwd="/work",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            preexec_fn=child_setup,  # noqa: PLW1509 - no threads exist at launch
        )

    def run(self, argv, env):
        self.child = self.launch(argv, env)
        self.write_state()
        thread = threading.Thread(target=self.heartbeat, daemon=True)
        thread.start()

        def forward(signum, frame):
            if self.child.poll() is None:
                try:
                    os.killpg(self.child.pid, signum)
                except (ProcessLookupError, PermissionError):
                    pass
            self.stop.set()

        for signum in (signal.SIGTERM, signal.SIGINT):
            signal.signal(signum, forward)
        try:
            for line in self.child.stdout:
                self.handle_line(line)
        finally:
            self.stop.set()
            if self.child.poll() is None:
                try:
                    os.killpg(self.child.pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
            try:
                self.child.wait(timeout=30)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.child.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                self.child.wait()
        return self.child.returncode or 0


def prepare_acp_command(acp, state, env, *, python_executable=None):
    """Wrap any non-agy ACP adapter in a basename-preserving ACP progress shim."""
    flag = env.get("TEAM_BUILDER_PROGRESS", "1").strip().lower()
    if flag in ("0", "false", "no") or acp[1:2] == ["agy-acp"]:
        return list(acp)
    real_bin = shutil.which(acp[0]) or acp[0]
    shim_dir = state / "tmp" / "acp-shim"
    shim_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Preserve the exact adapter basename (pi-acp, codex-acp, hermes-acp, etc.)
    # so buzz-acp's adapter-specific setup (PI_ACP_PI_COMMAND, CODEX_CONFIG, etc.)
    # activates identically while stdio flows through team_builder.acp_progress.
    shim_path = shim_dir / Path(acp[0]).name
    py = python_executable or sys.executable
    script = (
        "#!/bin/sh\n"
        f"exec {shlex.quote(py)} -m team_builder.worker acp-proxy "
        f'{shlex.quote(real_bin)} "$@"\n'
    )
    private_write(shim_path, script.encode())
    os.chmod(shim_path, 0o700)
    return [str(shim_path), *acp[1:]]


def build_gateway_argv(acp, state, managed, env):
    try:
        max_turn = int(env.get("BUZZ_ACP_MAX_TURN_DURATION") or "7200")
    except ValueError:
        max_turn = 7200
    try:
        idle = int(env.get("BUZZ_ACP_IDLE_TIMEOUT") or "5400")
    except ValueError:
        idle = 5400
    # buzz-acp strictly requires idle_timeout < max_turn_duration.
    if idle >= max_turn:
        idle = max(60, max_turn - 60)
    argv = [
        "buzz-acp",
        "--agent-command",
        acp[0],
        "--system-prompt-file",
        str(state / "SOUL.md"),
        "--idle-timeout",
        str(idle),
    ]
    # buzz-acp's --agent-args default is "acp"; always pass it explicitly.
    argv.append("--agent-args=" + ",".join(acp[1:]))
    if (managed / "rules.toml").exists():
        argv += ["--subscribe", "config", "--config", "/run/team/rules.toml"]
    observer_opt = env.get("BUZZ_ACP_RELAY_OBSERVER", "").strip().lower()
    if observer_opt in ("1", "true", "yes") or (
        observer_opt not in ("0", "false", "no") and is_human_owner_attested(env)
    ):
        argv.append("--relay-observer")
    return argv


def gateway():
    managed = Path("/run/team")
    state = state_dir()
    with (managed / ".config.lock").open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        verify_bundle(managed)
        env = config(managed)
        prepare(managed, env)
        applied_marker(state, managed)
    acp_cmd = prepare_acp_command(spec()["acp"], state, env)
    argv = build_gateway_argv(acp_cmd, state, managed, env)
    # Turn dispatch/delivery lines use target "pool::prompt" and tool activity uses
    # "acp::tool", which the default buzz_acp=info filter drops; state.db uses both.
    env.setdefault("RUST_LOG", "buzz_acp=info,pool=info,acp::tool=info")
    # Marks the agent process as buzz-acp-managed; Hermes gates the BUZZ_*
    # credential passthrough into terminal children on it.
    env["BUZZ_MANAGED_AGENT"] = "1"
    # Agent containers mount /tmp noexec; buzz-acp's Pi launcher is exec'd.
    tmp = state / "tmp"
    tmp.mkdir(mode=0o700, exist_ok=True)
    env["TMPDIR"] = str(tmp)
    # buzz-acp requires a ws(s):// relay URL; our managed URL is http(s)://.
    relay = env.get("BUZZ_RELAY_URL", "")
    if relay.startswith("http://"):
        env["BUZZ_RELAY_URL"] = "ws://" + relay[len("http://") :]
    elif relay.startswith("https://"):
        env["BUZZ_RELAY_URL"] = "wss://" + relay[len("https://") :]
    sys.exit(Gateway().run(argv, env))


def health():
    try:
        state = json.loads((state_dir() / "gateway_state.json").read_text())
        pid = state.get("pid")
        buzz = state.get("platforms", {}).get("buzz", {})
        writer = buzz.get("writer_pid")
        return bool(
            state.get("gateway_state") == "running"
            and pid
            and process_start_time(pid) == state.get("start_time")
            and buzz.get("state") == CONNECTED
            and writer
            and process_start_time(writer) is not None
        )
    except (OSError, ValueError, KeyError, TypeError):
        return False


def main():
    if sys.argv[1:] == ["health"]:
        raise SystemExit(0 if health() else 1)
    if sys.argv[1:] == ["restart"]:
        from .worker_supervisor import request_restart

        try:
            request_restart()
        except (OSError, ValueError, RuntimeError):
            raise SystemExit(
                "Gateway supervisor unavailable; a runtime upgrade is required"
            ) from None
        return
    if os.getuid() != 10000:
        raise SystemExit("Workers must run as UID 10000")
    if sys.argv[1:2] == ["acp-proxy"]:
        from .acp_progress import serve_proxy

        if len(sys.argv) < 3:
            raise SystemExit("Usage: team-builder-worker acp-proxy <command> [args...]")
        raise SystemExit(serve_proxy(sys.argv[2:]))
    if sys.argv[1:] == ["agy-acp"]:
        from .agy_acp import serve

        raise SystemExit(serve())
    if sys.argv[1:] == ["agy-login"]:
        from .agy_acp import login

        raise SystemExit(login())
    if sys.argv[1:] == ["grok-login"]:
        from .harness_config import grok_login

        raise SystemExit(grok_login())
    if sys.argv[1:] != ["gateway"]:
        from .worker_supervisor import supervise

        supervise(
            [sys.executable, "-m", "team_builder.worker", "gateway"], os.environ.copy()
        )
        return
    gateway()


if __name__ == "__main__":
    main()
