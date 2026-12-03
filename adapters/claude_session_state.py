"""Read-only view of the Claude Code process that raised a hook.

Claude Code keeps one registry entry per live process at
~/.claude/sessions/<pid>.json with the session id and a status such as
"busy", "idle" or "waiting" (with waitingFor "permission prompt"). A hook's
parent process is that Claude process. Only owned regular files are read;
nothing is written, and no transcript or settings file is opened.
"""
import json
import os
import stat
import time

REGISTRY = os.path.join(os.path.expanduser("~"), ".claude", "sessions")


def _read_owned_json(path, limit=65536):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_size > limit:
            return None
        return json.loads(os.read(descriptor, limit + 1))
    finally:
        os.close(descriptor)


class NativePromptWatch:
    """Tells a PermissionRequest hook when Claude's own prompt was settled elsewhere.

    The phone question must close when the owner answers the same prompt at the
    Mac, otherwise it keeps offering Allow/Deny for a decision already made.
    Every uncertain reading returns False, which keeps the phone question open;
    True only withdraws the phone copy and never becomes a decision.
    """

    def __init__(self, session_id, pid=None):
        self.session_id = session_id
        self.pid = os.getppid() if pid is None else pid
        self.started_ms = int(time.time() * 1000)
        self.waiting_since = None

    def _entry(self):
        try:
            row = _read_owned_json(os.path.join(REGISTRY, str(self.pid) + ".json"))
        except (OSError, ValueError):
            return None
        if not isinstance(row, dict) or row.get("pid") != self.pid or row.get("sessionId") != self.session_id:
            return None
        return row

    def settled_elsewhere(self):
        if self.pid <= 1:
            return False
        try:
            os.kill(self.pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        row = self._entry()
        if row is None:
            return False
        status = row.get("status")
        changed = row.get("statusUpdatedAt")
        if status == "waiting" and row.get("waitingFor") == "permission prompt":
            if self.waiting_since is None:
                self.waiting_since = changed
                return False
            # A later prompt replaced this one between two readings.
            return isinstance(changed, int) and isinstance(self.waiting_since, int) and changed > self.waiting_since
        if self.waiting_since is not None:
            return True
        # The prompt was never seen waiting; only a finished turn proves it is over.
        return status == "idle" and isinstance(changed, int) and changed > self.started_ms
