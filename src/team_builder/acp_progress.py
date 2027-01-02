"""Generic ACP stdio progress sidecar and pass-through proxy for all harnesses.

Sits transparently between buzz-acp and any ACP adapter (hermes-acp, pi-acp,
codex-acp, opencode acp, devin acp, auggie --acp, grok agent stdio, agy-acp) to mirror live ACP
plan/checklist and tool activity out-of-band to Buzz NIP-38 profile status (buzz users
set-status) and a single in-place editable thread progress card (buzz messages
send / buzz messages edit) during long-running turns.
"""

import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

_SECRET_RE = re.compile(
    r"(?i)(?:bearer\s+\S+|(?:gh[pousr]_|github_pat_|sk-)[A-Za-z0-9_-]+|nsec1[a-z0-9]+"
    r"|(?:password|token|secret|api[_-]?key|authorization)\s*[:=]\s*\S+)"
)
_CHANNEL_TAG_RE = re.compile(
    r'\["h"\s*,\s*"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"\]'
)
_CHANNEL_HEADER_RE = re.compile(
    r"Channel:\s*[^\n]*\(#([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\)"
)
_REPLY_TO_RE = re.compile(r"--reply-to\s+([0-9a-f]{64})")
_EVENT_ID_RE = re.compile(r"Event ID:\s*([0-9a-f]{64})")
_INTERNAL_DELIVERY_MARKERS = (
    "buzz messages send",
    "buzz messages edit",
    "buzz users set-status",
    "buzz reactions",
    ".buzz-reply.md",
    ".buzz-status.md",
)


def _sanitize_label(value, limit=96):
    cleaned = _SECRET_RE.sub("[redacted]", " ".join(str(value or "").split()))
    cleaned = cleaned.replace("`", "'")
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 1] + "…"
    return cleaned


_VERBS = {
    "terminal": "Ran",
    "execute": "Ran",
    "bash": "Ran",
    "shell": "Ran",
    "read": "Read",
    "edit": "Wrote",
    "write": "Wrote",
    "delete": "Deleted",
    "move": "Moved",
    "search": "Searched",
    "grep": "Searched",
    "fetch": "Fetched",
    "think": "Thought",
}
_CD_PREFIX = re.compile(r"^(?:cd\s+\S+\s*(?:&&|;)\s*)+")
_ABS_PATH = re.compile(r"(?<![\w.-])/(?:[\w.@+-]+/)+([\w.@+-]+)")


def _tool_label(raw_title, kind="", limit=60):
    """Short, readable card line for one tool call: a verb for its kind and the gist
    ("Ran `beacon-intel news --ticker GOOGL …`", "Read `.googl.json`")."""
    title = _sanitize_label(raw_title, 400)
    head, sep, rest = title.partition(": ")
    key = head.strip().lower()
    if sep and (key in _VERBS or len(key) <= 24):
        detail = rest
    else:
        key, detail = str(kind or "").strip().lower(), title
    verb = _VERBS.get(key) or (
        head.strip()[:1].upper() + head.strip()[1:] if sep and key else ""
    )
    detail = _CD_PREFIX.sub("", detail.strip())
    detail = _ABS_PATH.sub(r"\1", detail)
    if not detail:
        return verb or "Tool call"
    if len(detail) > limit:
        detail = detail[: limit - 1].rstrip() + "…"
    return f"{verb} `{detail}`" if verb else f"`{detail}`"


def _format_elapsed(seconds):
    total = max(0, int(seconds))
    if total < 60:
        return f"{total}s"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, mins = divmod(minutes, 60)
    return f"{hours}h {mins:02d}m"


def extract_turn_target(params):
    """Extract (channel_id, reply_to_id) from a buzz-acp session/prompt payload."""
    if not isinstance(params, dict):
        return None, None
    blocks = params.get("prompt")
    if isinstance(blocks, str):
        text = blocks
    elif isinstance(blocks, list):
        text = "\n".join(
            str(b.get("text", ""))
            for b in blocks
            if isinstance(b, dict) and b.get("text")
        )
    else:
        return None, None
    ch_matches = _CHANNEL_TAG_RE.findall(text) or _CHANNEL_HEADER_RE.findall(text)
    channel_id = ch_matches[-1] if ch_matches else None
    reply_matches = _REPLY_TO_RE.findall(text) or _EVENT_ID_RE.findall(text)
    reply_to_id = reply_matches[-1] if reply_matches else None
    return channel_id, reply_to_id


def _buzz_http_env():
    env = dict(os.environ)
    relay = env.get("BUZZ_RELAY_URL", "")
    if relay.startswith("ws://"):
        env["BUZZ_RELAY_URL"] = "http://" + relay[len("ws://") :]
    elif relay.startswith("wss://"):
        env["BUZZ_RELAY_URL"] = "https://" + relay[len("wss://") :]
    return env


def _default_buzz_runner(argv, stdin_text=None):
    try:
        proc = subprocess.run(
            argv,
            input=stdin_text,
            env=_buzz_http_env(),
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        return proc.returncode, proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def _step_checkbox(status):
    s = str(status or "").lower()
    if s in ("done", "completed", "complete"):
        return "[x]"
    if s in ("in_progress", "running", "active"):
        return "[▶]"
    if s in ("failed", "error"):
        return "[!]"
    if s == "skipped":
        return "[-]"
    return "[ ]"


class ProgressTracker:
    """Out-of-band Buzz status & editable thread progress card driven by ACP updates."""

    def __init__(
        self,
        *,
        buzz_runner=None,
        clock=time.monotonic,
        enabled=None,
        status_delay=10.0,
        card_delay=25.0,
        status_interval=15.0,
        card_interval=20.0,
        tick_interval=2.0,
    ):
        if enabled is None:
            flag = os.environ.get("TEAM_BUILDER_PROGRESS", "1").strip().lower()
            enabled = flag not in ("0", "false", "no") and (
                buzz_runner is not None or shutil.which("buzz") is not None
            )
        self.enabled = bool(enabled)
        self.runner = buzz_runner or _default_buzz_runner
        self.clock = clock
        self.status_delay = status_delay
        self.card_delay = card_delay
        self.status_interval = status_interval
        self.card_interval = card_interval
        self.tick_interval = tick_interval

        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._jobs = queue.Queue()
        self._closed = False
        self._turn = None
        self._worker = None
        if self.enabled:
            self._worker = threading.Thread(target=self._run, daemon=True)
            self._worker.start()

    def start_turn(self, prompt_id, params=None):
        if not self.enabled:
            return
        channel_id, reply_to_id = extract_turn_target(params or {})
        now = self.clock()
        with self._lock:
            previous = self._turn
            self._turn = {
                "id": prompt_id,
                "started_at": now,
                "channel_id": channel_id,
                "reply_to_id": reply_to_id,
                "steps": [],
                "active_tools": {},
                "current_tool": "",
                "recent_tools": [],
                "tool_count": 0,
                "failed_tools": set(),
                "agent_replied": False,
                "status_set": False,
                "last_status": "",
                "last_status_at": -1e9,
                "card_event_id": None,
                "last_card": "",
                "last_card_at": -1e9,
            }
            if previous and (previous["status_set"] or previous["card_event_id"]):
                self._jobs.put(("finalize", dict(previous), False))
        self._wake.set()

    def on_update(self, update):
        if not self.enabled or not isinstance(update, dict):
            return
        kind = update.get("sessionUpdate")
        with self._lock:
            turn = self._turn
            if turn is None:
                return
            if kind == "plan":
                raw_entries = update.get("entries") or update.get("steps") or []
                parsed = []
                for entry in raw_entries[:12]:
                    if not isinstance(entry, dict):
                        continue
                    label = _sanitize_label(
                        entry.get("content") or entry.get("title") or "", 110
                    )
                    if label:
                        parsed.append((label, str(entry.get("status") or "pending")))
                if parsed:
                    turn["steps"] = parsed
                    self._wake.set()
            elif kind == "tool_call":
                raw_title = str(update.get("title") or "")
                raw_input = json.dumps(
                    update.get("rawInput") or update.get("input") or ""
                )
                combined = (raw_title + " " + raw_input).lower()
                if "buzz messages send" in combined:
                    turn["agent_replied"] = True
                    return
                if any(m in combined for m in _INTERNAL_DELIVERY_MARKERS):
                    return
                label = _tool_label(raw_title, update.get("kind") or "")
                tool_id = str(update.get("toolCallId") or "")
                turn["tool_count"] += 1
                if tool_id:
                    turn["active_tools"][tool_id] = label
                turn["current_tool"] = label
                if not turn["recent_tools"] or turn["recent_tools"][-1] != label:
                    turn["recent_tools"] = [*turn["recent_tools"][-5:], label]
                self._wake.set()
            elif kind == "tool_call_update":
                raw_title = str(update.get("title") or "")
                raw_input = json.dumps(
                    update.get("rawInput") or update.get("input") or ""
                )
                combined = (raw_title + " " + raw_input).lower()
                if "buzz messages send" in combined:
                    turn["agent_replied"] = True
                tool_id = str(update.get("toolCallId") or "")
                status = str(update.get("status") or "").lower()
                if (
                    raw_title
                    and not any(m in combined for m in _INTERNAL_DELIVERY_MARKERS)
                    and status
                    not in ("completed", "done", "failed", "error", "cancelled")
                ):
                    refined = _tool_label(raw_title, update.get("kind") or "")
                    if refined:
                        if tool_id:
                            turn["active_tools"][tool_id] = refined
                        turn["current_tool"] = refined
                        if (
                            not turn["recent_tools"]
                            or turn["recent_tools"][-1] != refined
                        ):
                            turn["recent_tools"] = [*turn["recent_tools"][-5:], refined]
                if tool_id and status in (
                    "completed",
                    "done",
                    "failed",
                    "error",
                    "cancelled",
                ):
                    ended = turn["active_tools"].pop(tool_id, None)
                    if ended and status in ("failed", "error"):
                        turn["failed_tools"].add(ended)
                    if turn["active_tools"]:
                        turn["current_tool"] = list(turn["active_tools"].values())[-1]

    def finish_turn(self, prompt_id, *, ok=True):
        if not self.enabled:
            return
        with self._lock:
            if self._turn is None or self._turn["id"] != prompt_id:
                return
            snapshot = {
                **self._turn,
                "steps": list(self._turn["steps"]),
                "recent_tools": list(self._turn["recent_tools"]),
                "failed_tools": set(self._turn["failed_tools"]),
                "finished_at": self.clock(),
            }
            self._turn = None
            if snapshot["status_set"] or snapshot["card_event_id"]:
                self._jobs.put(("finalize", snapshot, ok))
                self._wake.set()

    def sync(self):
        """Process any currently due tick/finalization synchronously (for tests)."""
        if not self.enabled:
            return
        done = threading.Event()
        self._jobs.put(("sync", done, None))
        self._wake.set()
        done.wait(timeout=5.0)

    def close(self):
        if not self.enabled:
            return
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._turn and (self._turn["status_set"] or self._turn["card_event_id"]):
                snapshot = {
                    **self._turn,
                    "steps": list(self._turn["steps"]),
                    "recent_tools": list(self._turn["recent_tools"]),
                    "failed_tools": set(self._turn["failed_tools"]),
                    "finished_at": self.clock(),
                }
                self._jobs.put(("finalize", snapshot, False))
            self._turn = None
        self._wake.set()
        if self._worker is not None:
            self._worker.join(timeout=5.0)

    def _format_status_line(self, snap, elapsed):
        timer = _format_elapsed(elapsed)
        steps = snap["steps"]
        if steps:
            done_count = sum(
                1
                for _, st in steps
                if st.lower() in ("done", "completed", "complete", "skipped")
            )
            active = next(
                (
                    title
                    for title, st in steps
                    if st.lower() in ("in_progress", "running", "active")
                ),
                None,
            )
            headline = active or snap["current_tool"] or steps[-1][0]
            prefix = f"[{min(done_count + 1, len(steps))}/{len(steps)}] "
        else:
            prefix = ""
            headline = snap["current_tool"] or "Working"
        text = f"{prefix}{headline} ({timer})"
        return text[:96]

    def _format_card(self, snap, elapsed, *, final=None):
        timer = _format_elapsed(elapsed)
        if final is None:
            header = f"⏳ **Working on request** *({timer} elapsed)*"
        elif final:
            header = f"✅ **Work log** *(completed in {timer})*"
        else:
            header = f"⏹️ **Work log** *(interrupted after {timer})*"
        count = snap.get("tool_count", 0)
        if count and not snap["steps"]:
            header += f" · {count} step{'s' if count != 1 else ''}"
        lines = [header]
        if snap["steps"]:
            for title, status in snap["steps"]:
                box = (
                    "[x]"
                    if final is True and _step_checkbox(status) == "[▶]"
                    else _step_checkbox(status)
                )
                lines.append(f"- {box} {title}")
        elif snap["recent_tools"]:
            earlier = count - len(snap["recent_tools"])
            if earlier > 0:
                lines.append(f"- *+{earlier} earlier*")
            failed = snap.get("failed_tools") or set()
            for tool in snap["recent_tools"]:
                if final is None and tool == snap["current_tool"]:
                    lines.append(f"- ▶ {tool}")
                else:
                    lines.append(f"- ⚠️ {tool}" if tool in failed else f"- {tool}")
        if final is None and snap["current_tool"] and snap["steps"]:
            lines.append(f"*Current activity:* {snap['current_tool']}")
        return "\n".join(lines) + "\n"

    def _tick_active_turn(self):
        now = self.clock()
        with self._lock:
            turn = self._turn
            if turn is None:
                return
            elapsed = now - turn["started_at"]
            has_work_activity = bool(turn["steps"] or turn["recent_tools"])
            want_status = (
                elapsed >= self.status_delay or len(turn["steps"]) >= 2
            ) and (
                not turn["status_set"]
                or (now - turn["last_status_at"]) >= self.status_interval
            )
            want_card = (
                bool(turn["channel_id"] and turn["reply_to_id"])
                and elapsed >= self.card_delay
                and (
                    (
                        turn["card_event_id"] is None
                        and not turn["agent_replied"]
                        and has_work_activity
                    )
                    or (
                        turn["card_event_id"] is not None
                        and (now - turn["last_card_at"]) >= self.card_interval
                    )
                )
            )
            if not want_status and not want_card:
                return
            snap = {
                **turn,
                "steps": list(turn["steps"]),
                "recent_tools": list(turn["recent_tools"]),
                "failed_tools": set(turn["failed_tools"]),
            }
            turn_id = turn["id"]

        if want_status:
            status_line = self._format_status_line(snap, elapsed)
            if status_line != snap["last_status"]:
                rc, _ = self.runner(
                    [
                        "buzz",
                        "users",
                        "set-status",
                        "--emoji",
                        "⚙️",
                        "--text",
                        status_line,
                    ]
                )
                if rc == 0:
                    with self._lock:
                        if self._turn and self._turn["id"] == turn_id:
                            self._turn["status_set"] = True
                            self._turn["last_status"] = status_line
                            self._turn["last_status_at"] = self.clock()

        if want_card:
            card = self._format_card(snap, elapsed, final=None)
            if snap["card_event_id"] is None:
                rc, stdout = self.runner(
                    [
                        "buzz",
                        "messages",
                        "send",
                        "--channel",
                        snap["channel_id"],
                        "--reply-to",
                        snap["reply_to_id"],
                        "--content",
                        "-",
                    ],
                    stdin_text=card,
                )
                event_id = None
                if rc == 0 and stdout:
                    try:
                        parsed = json.loads(stdout)
                        candidate = parsed.get("event_id")
                        if isinstance(candidate, str) and len(candidate) == 64:
                            event_id = candidate
                    except ValueError:
                        pass
                if event_id:
                    with self._lock:
                        if self._turn and self._turn["id"] == turn_id:
                            self._turn["card_event_id"] = event_id
                            self._turn["last_card"] = card
                            self._turn["last_card_at"] = self.clock()
            elif card != snap["last_card"]:
                # `buzz messages edit` has no stdin form ('-' would become the text)
                rc, _ = self.runner(
                    [
                        "buzz",
                        "messages",
                        "edit",
                        "--event",
                        snap["card_event_id"],
                        "--content",
                        card,
                    ]
                )
                if rc == 0:
                    with self._lock:
                        if self._turn and self._turn["id"] == turn_id:
                            self._turn["last_card"] = card
                            self._turn["last_card_at"] = self.clock()

    def _finalize_turn(self, snap, ok):
        elapsed = snap.get("finished_at", self.clock()) - snap["started_at"]
        if snap.get("status_set"):
            self.runner(["buzz", "users", "set-status", "--clear"])
        if snap.get("card_event_id"):
            card = self._format_card(snap, elapsed, final=bool(ok))
            self.runner(
                [
                    "buzz",
                    "messages",
                    "edit",
                    "--event",
                    snap["card_event_id"],
                    "--content",
                    card,
                ]
            )

    def _drain_jobs(self):
        while True:
            try:
                kind, payload, ok = self._jobs.get_nowait()
            except queue.Empty:
                break
            if kind == "finalize":
                self._finalize_turn(payload, ok)
            elif kind == "sync":
                self._tick_active_turn()
                payload.set()

    def _run(self):
        while True:
            self._wake.wait(timeout=self.tick_interval)
            self._wake.clear()
            self._drain_jobs()
            self._tick_active_turn()
            self._drain_jobs()
            with self._lock:
                if self._closed and self._jobs.empty():
                    return


def _launch(argv, env=None):
    def child_setup():
        try:
            import ctypes

            ctypes.CDLL("libc.so.6").prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
        except (AttributeError, OSError):
            pass

    return subprocess.Popen(
        argv,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        errors="replace",
        preexec_fn=child_setup if sys.platform.startswith("linux") else None,  # noqa: PLW1509
    )


def serve_proxy(argv, *, stdin=None, stdout=None, tracker=None):
    """Transparent ACP JSON-RPC stdio pass-through with out-of-band ProgressTracker."""
    if not argv:
        raise ValueError("ACP adapter command is required")
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    progress = tracker if tracker is not None else ProgressTracker()
    child = _launch(list(argv))
    write_lock = threading.Lock()
    state_lock = threading.Lock()
    active_prompts = set()

    def close_child_stdin():
        with write_lock:
            if child.stdin and not child.stdin.closed:
                try:
                    child.stdin.close()
                except OSError:
                    pass

    def send_child(line):
        with write_lock:
            if child.stdin and not child.stdin.closed:
                child.stdin.write(line)
                child.stdin.flush()
                return True
        return False

    def send_client(line):
        stdout.write(line)
        stdout.flush()

    def forward_requests():
        try:
            for line in stdin:
                try:
                    msg = json.loads(line)
                except ValueError:
                    msg = None
                if (
                    isinstance(msg, dict)
                    and msg.get("method") == "session/prompt"
                    and "id" in msg
                ):
                    with state_lock:
                        active_prompts.add(msg["id"])
                    progress.start_turn(msg["id"], msg.get("params"))
                if not send_child(line):
                    break
        except (OSError, ValueError):
            pass
        finally:
            close_child_stdin()

    if threading.current_thread() is threading.main_thread():

        def forward_signal(signum, _frame):
            if child.poll() is None:
                try:
                    child.send_signal(signum)
                except (ProcessLookupError, PermissionError):
                    pass

        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, forward_signal)

    reader = threading.Thread(target=forward_requests, daemon=True)
    reader.start()
    try:
        for line in child.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                send_client(line)
                continue
            if isinstance(msg, dict):
                if msg.get("method") == "session/update":
                    params = msg.get("params")
                    if isinstance(params, dict):
                        progress.on_update(params.get("update"))
                elif "id" in msg and ("result" in msg or "error" in msg):
                    msg_id = msg.get("id")
                    is_prompt_reply = False
                    with state_lock:
                        if msg_id in active_prompts:
                            active_prompts.discard(msg_id)
                            is_prompt_reply = True
                    if is_prompt_reply:
                        stop_reason = (
                            msg.get("result", {}).get("stopReason")
                            if isinstance(msg.get("result"), dict)
                            else None
                        )
                        ok = "error" not in msg and stop_reason != "cancelled"
                        progress.finish_turn(msg_id, ok=ok)
            send_client(line)
    finally:
        progress.close()
        close_child_stdin()
        if child.poll() is None:
            try:
                child.terminate()
            except (ProcessLookupError, PermissionError):
                pass
        try:
            child.wait(timeout=15)
        except subprocess.TimeoutExpired:
            try:
                child.kill()
            except (ProcessLookupError, PermissionError):
                pass
            child.wait()
    return child.returncode or 0
