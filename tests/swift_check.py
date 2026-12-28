"""Running a compiled Swift check so that it cannot get out of hand.

The app starts itself again, with --probe-tone, as the helper that makes the
probe's sound. A check that compiled in that code and did not know the flag ran
itself over and over (2026-12-28). So every check leaves at once when given the
flag, and is run here: in a session of its own, with room for only so many more
processes, ended with all it started when its time is up or the computer gets
busy, and looked for after.

"All it started" is found two ways, since neither is enough alone: everything
seen below it while it ran (by parent, or in its group), and everything whose
command line names its folder, which also finds a copy of itself whose parent
left before it was seen. The folder is matched by its own name, not its path:
/var/... and /private/var/... are one folder."""
import os
import pathlib
import re
import signal
import subprocess
import tempfile
import time

try:
    import resource
except ImportError:  # Windows: what runs a check is used by the Mac app's tests alone, skipped there
    resource = None

# First in every check's main.swift.
HELPER_LEAVES = 'import Foundation\nif CommandLine.arguments.contains("--probe-tone") { exit(0) }\n'
MORE_PROCESSES = 100
BUSY = 20          # the 1-minute load at which a running check is ended
GRACE = 1.0        # for what it told to go just before it left


def _ids(*command):
    return [int(n) for n in subprocess.run(command, capture_output=True, text=True).stdout.split()]


def _processes():
    """pid → (parent, group, when it started) of everything running."""
    table = subprocess.run(["ps", "-axo", "pid=,ppid=,pgid=,lstart="], capture_output=True, text=True).stdout
    found = {}
    for line in table.splitlines():
        pid, parent, group, since = line.split(None, 3)
        found[int(pid)] = int(parent), int(group), since.strip()
    return found


def _note(root, seen):
    """Add to `seen` (pid → when it started) everything now below `root` or in its group."""
    now = _processes()
    # A number that has since gone to another process is not the one that was seen.
    ours = {pid for pid, since in seen.items() if pid in now and now[pid][2] == since} | {root}
    while True:
        more = {pid for pid, (parent, group, _) in now.items() if (parent in ours or group == root) and pid not in ours}
        if not more:
            break
        ours |= more
    seen.update({pid: now[pid][2] for pid in ours if pid in now and pid != root})


def _left(root, name, seen):
    """What is still running of this check."""
    _note(root, seen)
    now = _processes()
    left = {pid for pid, since in seen.items() if pid in now and now[pid][2] == since}
    left |= set(_ids("pgrep", "-f", "/" + re.escape(name) + "/"))
    return left - {root, os.getpid()}


def _clear(root, name, seen):
    """End what did not go by itself, and say how many there were."""
    until = time.monotonic() + GRACE
    while _left(root, name, seen) and time.monotonic() < until:
        time.sleep(0.05)
    ended, until = set(), time.monotonic() + 5
    while True:
        left = _left(root, name, seen)
        if not left or time.monotonic() > until:
            return len(ended | left)
        for pid in left:
            try:
                os.kill(pid, signal.SIGKILL)
                ended.add(pid)
            except (ProcessLookupError, PermissionError):
                pass
        time.sleep(0.05)


def run_check(binary, *args, timeout=300):
    """(return code, stdout, stderr) of the check; raises if anything of it was left running."""
    folder = pathlib.Path(binary).resolve().parent
    assert len(folder.name) >= 8, f"a check needs a folder with a name of its own: {folder}"
    hard = resource.getrlimit(resource.RLIMIT_NPROC)[1]
    room = len(_ids("ps", "-U", str(os.getuid()), "-o", "pid=")) + MORE_PROCESSES
    if hard != resource.RLIM_INFINITY:
        room = min(room, hard)

    def limit():
        resource.setrlimit(resource.RLIMIT_NPROC, (room, hard))

    # Into files, not pipes: a child that keeps a pipe open would hold the wait until it left.
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as out, \
            tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as err:
        process = subprocess.Popen([str(folder / pathlib.Path(binary).name), *map(str, args)], stdout=out,
                                   stderr=err, start_new_session=True, preexec_fn=limit)
        seen = {}
        until = time.monotonic() + timeout
        try:
            while True:
                _note(process.pid, seen)
                if process.poll() is not None:
                    break
                if time.monotonic() > until:
                    raise subprocess.TimeoutExpired(process.args, timeout)
                if os.getloadavg()[0] > BUSY:
                    raise AssertionError(f"ended: the computer got busy while it ran (load {os.getloadavg()[0]:.0f})")
                time.sleep(0.05)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            left = _clear(process.pid, folder.name, seen)
        if left:
            raise AssertionError(f"the check left {left} processes running; they were ended")
        out.seek(0)
        err.seek(0)
        return process.returncode, out.read(), err.read()
