"""ACP stdio bridge, live progress sidecar, and Google OAuth helper for agy.

agy acp initializes every new session to the account tier's default model and
expects the ACP client to issue session/set_model for per-session overrides.
This thin stdio wrapper forwards JSON-RPC transparently while applying the
agent's configured model and full managed SOUL.md prompt on session creation,
and mirrors live ACP plan/tool progress via the shared ProgressTracker.
"""

import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

from .acp_progress import (
    ProgressTracker,
    _format_elapsed,
    _launch,
    _sanitize_label,
    extract_turn_target,
)
from .runtime import AGY_DEFAULT_MODEL

__all__ = [
    "NON_INTERACTIVE_NOTE",
    "PROXY_VARS",
    "ProgressTracker",
    "_format_elapsed",
    "_sanitize_label",
    "extract_turn_target",
    "login",
    "serve",
]

NON_INTERACTIVE_NOTE = (
    "\n\nYou run non-interactively inside a Buzz chat bridge: do not call "
    "ask_question or wait for interactive terminal input, never emit sidecar:// "
    "links, and always deliver your final reply with the buzz CLI (buzz messages "
    "send). For multi-step or multi-minute tasks (such as PR implementation, PR "
    "reviews, or test suites), call update_steps as you progress and give each "
    "run_command a clear toolSummary: the worker bridge automatically mirrors "
    "your checklist and active tool to your Buzz profile status (buzz users "
    "set-status) and a single live-edited thread progress card (buzz messages "
    "edit). You may also edit a previously sent message in place with buzz "
    'messages edit --event <id> --content "$(cat /work/.buzz-reply.md)" when '
    "updating a status message (edit has no stdin form: --content - would "
    "replace the message with a literal '-').\n"
)
PROXY_VARS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
)


def _target_model(managed):
    try:
        doc = json.loads((Path(managed) / "harness.json").read_text())
        return doc.get("model") or AGY_DEFAULT_MODEL
    except (OSError, ValueError, TypeError):
        return AGY_DEFAULT_MODEL


def _system_prompt(state):
    path = Path(state) / "SOUL.md"
    try:
        text = path.read_text()
    except OSError:
        return ""
    return (text + NON_INTERACTIVE_NOTE) if text.strip() else ""


def _inject_prompt(params, prompt):
    if not prompt or not isinstance(params, dict):
        return params
    out = dict(params)
    meta = dict(out.get("_meta") or {})
    agy = dict(meta.get("antigravity") or {})
    sys_prompt = dict(agy.get("systemPrompt") or {})
    existing = sys_prompt.get("append")
    sys_prompt["append"] = (
        f"{existing}\n\n{prompt}"
        if isinstance(existing, str) and existing.strip()
        else prompt
    )
    agy["systemPrompt"] = sys_prompt
    meta["antigravity"] = agy
    out["_meta"] = meta
    return out


def serve(
    argv=None,
    *,
    managed=Path("/run/team"),
    state=None,
    stdin=None,
    stdout=None,
    tracker=None,
):
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    state = Path(state) if state is not None else (Path.home() / ".team-builder")
    target_model = _target_model(managed)
    prompt = _system_prompt(state)
    progress = tracker if tracker is not None else ProgressTracker()
    command = argv or [
        "agy",
        "acp",
        "--dangerously-skip-permissions",
        "--disable-telemetry",
    ]
    child = _launch(command)
    write_lock = threading.Lock()
    state_lock = threading.Lock()
    pending_sessions = set()
    active_prompts = set()
    deferred = {}
    stdin_done = False
    counter = 0

    def close_child_stdin():
        with write_lock:
            if child.stdin and not child.stdin.closed:
                try:
                    child.stdin.close()
                except OSError:
                    pass

    def maybe_close_child_stdin():
        with state_lock:
            ready = stdin_done and not pending_sessions and not deferred
        if ready:
            close_child_stdin()

    def send_child(payload):
        line = payload if isinstance(payload, str) else json.dumps(payload) + "\n"
        with write_lock:
            if child.stdin and not child.stdin.closed:
                child.stdin.write(line)
                child.stdin.flush()
                return True
        return False

    def send_client(payload):
        line = payload if isinstance(payload, str) else json.dumps(payload) + "\n"
        stdout.write(line)
        stdout.flush()

    def forward_requests():
        nonlocal stdin_done
        try:
            for line in stdin:
                outbound = line
                try:
                    msg = json.loads(line)
                except ValueError:
                    msg = None
                if isinstance(msg, dict):
                    method = msg.get("method")
                    if (
                        method in ("session/new", "session/load", "session/resume")
                        and "id" in msg
                    ):
                        if method == "session/new" and prompt:
                            msg = {
                                **msg,
                                "params": _inject_prompt(
                                    msg.get("params") or {}, prompt
                                ),
                            }
                            outbound = json.dumps(msg) + "\n"
                        with state_lock:
                            pending_sessions.add(msg["id"])
                    elif method == "session/prompt" and "id" in msg:
                        with state_lock:
                            active_prompts.add(msg["id"])
                        progress.start_turn(msg["id"], msg.get("params"))
                if not send_child(outbound):
                    break
        except (OSError, ValueError):
            pass
        finally:
            with state_lock:
                stdin_done = True
            maybe_close_child_stdin()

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
            if not isinstance(msg, dict):
                send_client(line)
                continue
            if msg.get("method") == "session/update":
                params = msg.get("params")
                if isinstance(params, dict):
                    progress.on_update(params.get("update"))
                send_client(line)
                continue
            msg_id = msg.get("id")
            with state_lock:
                internal = isinstance(msg_id, str) and msg_id in deferred
                if internal:
                    orig_id, orig_msg = deferred.pop(msg_id)
            if internal:
                if "error" in msg:
                    send_client(
                        {"jsonrpc": "2.0", "id": orig_id, "error": msg["error"]}
                    )
                else:
                    models = orig_msg.get("result", {}).get("models")
                    if isinstance(models, dict):
                        models["currentModelId"] = target_model
                    send_client(orig_msg)
                maybe_close_child_stdin()
                continue
            is_session_reply = False
            is_prompt_reply = False
            if "id" in msg:
                with state_lock:
                    if msg_id in pending_sessions:
                        pending_sessions.discard(msg_id)
                        is_session_reply = True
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
            if (
                is_session_reply
                and target_model
                and isinstance(msg.get("result"), dict)
            ):
                sid = msg["result"].get("sessionId")
                current = (msg["result"].get("models") or {}).get("currentModelId")
                if sid and current != target_model:
                    counter += 1
                    req_id = f"__tb_set_model_{counter}"
                    with state_lock:
                        deferred[req_id] = (msg_id, msg)
                    if send_child(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "method": "session/set_model",
                            "params": {"sessionId": sid, "modelId": target_model},
                        }
                    ):
                        continue
                    with state_lock:
                        deferred.pop(req_id, None)
            send_client(line)
            if is_session_reply:
                maybe_close_child_stdin()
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


def login(argv=None, *, managed=Path("/run/team")):
    env = dict(os.environ)
    try:
        values = json.loads((Path(managed) / "env.json").read_text())
        for key in (*PROXY_VARS, "HOME"):
            if key in values:
                env[key] = str(values[key])
    except (OSError, ValueError, TypeError):
        pass
    env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] = "1"
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "1"
    result = subprocess.run(
        argv or ["agy", "login", "--no-browser"],
        env=env,
        check=False,
    )
    if result.returncode == 0:
        try:
            from .worker_supervisor import request_restart

            request_restart()
            print("Google OAuth sign-in saved; restarting agent gateway.", flush=True)
        except (OSError, ValueError, RuntimeError):
            print(
                "Google OAuth sign-in saved; restart the agent gateway if it was already running.",
                flush=True,
            )
    return result.returncode


if __name__ == "__main__":
    if sys.argv[1:] == ["--login"]:
        raise SystemExit(login())
    raise SystemExit(serve())
