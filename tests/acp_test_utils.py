"""Bounded stdio exchanges for ACP integration tests (Windows and POSIX)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
from collections import deque


class _Connection:
    def __init__(self, proc):
        self.proc = proc
        self.stdout_tail = deque(maxlen=20)
        self.phase = "starting exchange"

    def send(self, msg):
        self.phase = f"sending message id={msg.get('id')}"
        self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def read_until_id(self, target_id, on_message=None):
        self.phase = f"waiting for response id={target_id}"
        msgs = []
        for line in self.proc.stdout:
            self.stdout_tail.append(line.rstrip()[-2000:])
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            msgs.append(msg)
            if msg.get("id") == target_id:
                return msgs
            if on_message is not None:
                reply = on_message(msg)
                if reply is not None:
                    self.send(reply)
                    self.phase = f"waiting for response id={target_id}"
        raise EOFError(f"ACP stdout closed before response id={target_id}")


def run_acp_exchange(command, env, exchange, *, timeout=12, cwd=None):
    """Run an interactive exchange under one deadline, then reap the child.

    The callback owns stdin/stdout, including permission replies. Keeping all
    blocking pipe I/O off the test thread avoids POSIX-only pipe selectors and
    also bounds writes when a child stops reading. Stderr goes to a temporary
    file so a noisy child cannot fill a second pipe and deadlock.
    """
    deadline = time.monotonic() + timeout
    env = {**env, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    with tempfile.TemporaryFile() as stderr:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
            encoding="utf-8",
            cwd=cwd,
            env=env,
            bufsize=1,
        )
        connection = _Connection(proc)
        results = []
        errors = []

        def work():
            try:
                results.append(exchange(connection))
            except BaseException as exc:
                errors.append(exc)
            finally:
                # Only the I/O owner closes the pipes; closing a buffered
                # stream in another thread while a read is blocked can hang.
                for stream in (proc.stdin, proc.stdout):
                    try:
                        stream.close()
                    except OSError:
                        pass

        worker = threading.Thread(target=work, daemon=True)
        timed_out = False
        try:
            worker.start()
            worker.join(max(0, deadline - time.monotonic()))
            timed_out = worker.is_alive()
        finally:
            # Kill even on success: the server normally waits for more input.
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=3)
            if worker.ident is not None:
                worker.join(timeout=1)
            else:
                proc.stdin.close()
                proc.stdout.close()

        # Limit error output while retaining the old full-stderr return value
        # for successful exchanges. Never wait for stderr EOF.
        stderr.seek(0, os.SEEK_END)
        end = stderr.tell()
        stderr.seek(max(0, end - 8000) if timed_out or errors else 0)
        err = stderr.read(end - stderr.tell()).decode("utf-8", errors="replace")

    if timed_out or errors:
        reason = (f"ACP timed out after {timeout}s {connection.phase}"
                  if timed_out else f"ACP exchange failed: {errors[0]}")
        diagnostic = (
            f"{reason} (exit code {proc.returncode})\n"
            f"stdout tail:\n" + "\n".join(connection.stdout_tail.copy()) +
            f"\nstderr tail:\n{err}"
        )
        raise AssertionError(diagnostic) from (errors[0] if errors else None)
    return results[0], err, proc.returncode
