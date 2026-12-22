"""Bounded scheduler. The admission lock is never held while probing or calling."""
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import facetime_async_worker as worker
import facetime_txn as txn
from facetime_runtime import option, require_recipient

ACTIVE = {"starting", "running"}
POLICIES = {"reject", "drop_if_busy", "queue"}


def settings(policy=None, ttl=None):
    default = option("scheduler", "busy_policy", "reject")
    mode = default if policy is None else policy
    if default not in POLICIES or mode not in POLICIES:
        raise ValueError("Unsupported busy policy")
    if mode == "queue" and default != "queue":
        raise ValueError("Queue disabled by operator")
    size = option("scheduler", "queue_max_size", 10)
    maximum = option("scheduler", "queue_ttl_seconds", 900)
    delay = option("scheduler", "inter_call_delay_seconds", 5)
    ttl = maximum if ttl is None else ttl
    for value, low, high in [(size, 1, 100), (maximum, 1, 3600),
                             (ttl, 1, maximum), (delay, 1, 300)]:
        if type(value) is not int or not low <= value <= high:
            raise ValueError("Invalid scheduler setting")
    return mode, size, ttl, delay


def bound_recipient(value=None):
    return hashlib.sha256((value or require_recipient()).encode()).hexdigest()


def records(folder):
    now = time.time()
    rows = []
    for file in folder.glob("*.json"):
        row = json.loads(file.read_text())
        if row.get("state") == "queued" and now >= row["expires_at"]:
            finish(row, "expired")
        rows.append(row)
    return rows


def waiting(rows):
    return sorted((r for r in rows if r.get("state") == "queued"),
                  key=lambda r: r["sequence"])


def finish(row, state):
    row.pop("args", None)
    row.update(state=state, ok=False, completed_at=time.time())
    worker.atomic(row["request_id"], row)


@contextmanager
def admission():
    folder = worker.STATE
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (folder.parent / "requests.lock").open("a+") as guard:
        os.fchmod(guard.fileno(), 0o600)
        fcntl.flock(guard, fcntl.LOCK_EX)
        yield records(folder)


def summary(row, position):
    return dict(request_id=row["request_id"], state=row["state"],
                position=position, created_at=row["created_at"],
                expires_at=row["expires_at"], reason=row.get("reason"))


def inspect(cancel=None, clear=False):
    with admission() as rows:
        jobs = waiting(rows)
        removed = []
        for row in jobs:
            if clear or row["request_id"] == cancel:
                finish(row, "cancelled")
                removed.append(row["request_id"])
        return dict(cancelled=removed, queued=[
            summary(r, i) for i, r in enumerate(waiting(rows), 1)])


def wake():
    # The lock is inherited across exec. Admissions can only launch one drainer.
    with (worker.STATE.parent / "drain.lock").open("a+") as guard:
        fd = guard.fileno()
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(fd)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, pass_fds=(fd,))


def enqueue(request_id, fingerprint, args, rows, size, ttl):
    jobs = waiting(rows)
    if len(jobs) >= size:
        return dict(ok=False, request_id=request_id, state="rejected", code="QUEUE_FULL")
    now = time.time()
    row = dict(request_id=request_id, state="queued", ok=False,
               created_at=now, expires_at=now+ttl, fingerprint=fingerprint,
               recipient_digest=bound_recipient(), args=args,
               sequence=jobs[-1]["sequence"]+1 if jobs else 1)
    worker.atomic(request_id, row)
    try:
        wake()
    except OSError:
        finish(row, "failed")
        return dict(ok=False, request_id=request_id, state="failed", code="WORKER_FAILED")
    return dict(**summary(row, len(jobs)+1), ok=True, poll_tool="facetime_call_status")


def probe():
    """Read-only observations. The controller verifies both again under its own lock."""
    try:
        with txn.lockfile(txn.CALL_LOCK):
            if txn.snapshot()["stage"] not in {"IDLE", "DONE"}:
                return "RECOVERY_REQUIRED"
            root = worker.CONTROLLER.parent
            native = subprocess.run([sys.executable, str(root/"nanokvm-call-ui.py"),
                                     "native-idle"], capture_output=True, timeout=20)
            if native.returncode:
                return "NATIVE_BUSY" if b"NATIVE_BUSY" in native.stderr + native.stdout else "UNKNOWN"
            visual = subprocess.run([str(worker.CONTROLLER), "--status"],
                                    capture_output=True, text=True, timeout=35)
            if visual.returncode:
                return "UNKNOWN"
            for line in visual.stdout.splitlines():
                if line.startswith("KVM_UI_RESULT "):
                    state = json.loads(line.split(" ", 1)[1])["status"]
                    return None if state == "NONE" else "VISUAL_" + state
                if line.split()[:1] == ["STATE=NO_CALL_UI"]:
                    return None
    except RuntimeError as exc:
        return "CONTROLLER_BUSY" if str(exc).startswith("LOCK_BUSY") else "UNKNOWN"
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        pass
    return "UNKNOWN"


def delay_reason(rows, delay):
    if any(r.get("state") in ACTIVE for r in rows):
        return "CONTROLLER_BUSY"
    sync = worker.STATE.parent / "requests.json"
    if sync.exists():
        synchronous = json.loads(sync.read_text()).values()
        if any(time.time() < r.get("completed_at", 0) + delay for r in synchronous):
            return "INTER_CALL_DELAY"
        if any(r.get("state") == "reserved" and time.time()-r["created"] < 86400
               for r in synchronous):
            return "CONTROLLER_BUSY"
    history = [r for r in rows if r.get("started_at")]
    if history:
        last = max(history, key=lambda r: r["started_at"])
        if last.get("queued_dispatch") and not last.get("hangup_verified"):
            return "RECOVERY_REQUIRED"
        if time.time() < last.get("completed_at", time.time()) + delay:
            return "INTER_CALL_DELAY"


def dispatch():
    mode, _, _, delay = settings()
    with admission() as rows:
        jobs = waiting(rows)
        if not jobs:
            return False
        if mode != "queue":
            for job in jobs:
                finish(job, "cancelled")
            return False
        head = jobs[0]
        reason = delay_reason(rows, delay)
    reason = reason or probe()
    with admission() as rows:
        jobs = waiting(rows)
        if not jobs or jobs[0]["request_id"] != head["request_id"]:
            return bool(jobs)
        row = jobs[0]
        rid = row["request_id"]
        reason = reason or delay_reason(rows, delay)
        recipient = require_recipient()
        if settings()[0] != "queue" or row["recipient_digest"] != bound_recipient(recipient):
            finish(row, "cancelled")
            return True
        if reason:
            if row.get("reason") != reason:
                row.update(reason=reason)
                worker.atomic(rid, row)
            return True
        args = row.pop("args")
        row.pop("reason", None)
        now = time.time()
        row.update(state="starting", started_at=now, worker_pid=os.getpid(),
                   deadline_at=now+worker.MAX_RUNTIME, queued_dispatch=True)
        worker.atomic(rid, row)
    # Claim and payload removal precede all side effects. Never replay a claim.
    worker.run(rid, args, recipient)
    return True


def drain(fd):
    with os.fdopen(fd, "a+") as guard:
        while True:
            if dispatch():
                time.sleep(2)
                continue
            with admission() as rows:
                # Serialize the handoff with enqueue so no wakeup gets lost.
                if not waiting(rows):
                    guard.close()
                    return


if __name__ == "__main__":
    drain(int(sys.argv[1]))
