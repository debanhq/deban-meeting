"""Running a compiled Swift check so that it cannot get out of hand.

The app starts itself again, with --probe-tone, as the helper that makes the
probe's sound. A check that compiled in that code and did not know the flag ran
itself over and over (2026-12-28). So every check leaves at once when given the
flag, and is run here: in a session of its own, with room for only so many more
processes, ended with all it started when its time is up or the computer gets
busy, and looked for after."""
import os
import pathlib
import resource
import signal
import subprocess
import time

# First in every check's main.swift.
HELPER_LEAVES = 'import Foundation\nif CommandLine.arguments.contains("--probe-tone") { exit(0) }\n'
MORE_PROCESSES = 100
BUSY = 20          # the 1-minute load at which a running check is ended


def _ids(*command):
    return [int(n) for n in subprocess.run(command, capture_output=True, text=True).stdout.split()]


def _left(group, folder):
    """What is still running of this check: in its group, or started from its folder."""
    return set(_ids("pgrep", "-g", str(group))) | set(_ids("pgrep", "-f", str(folder) + "/"))


def _end(pids):
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def run_check(binary, *args, timeout=300):
    """(return code, stdout, stderr) of the check; raises if anything of it was left running."""
    folder = pathlib.Path(binary).resolve().parent
    hard = resource.getrlimit(resource.RLIMIT_NPROC)[1]
    room = len(_ids("ps", "-U", str(os.getuid()), "-o", "pid=")) + MORE_PROCESSES
    if hard != resource.RLIM_INFINITY:
        room = min(room, hard)

    def limit():
        resource.setrlimit(resource.RLIMIT_NPROC, (room, hard))

    process = subprocess.Popen([str(folder / pathlib.Path(binary).name), *map(str, args)], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, start_new_session=True, preexec_fn=limit)
    until = time.monotonic() + timeout
    try:
        while True:
            try:
                out, err = process.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() > until:
                    raise
                if os.getloadavg()[0] > BUSY:
                    raise AssertionError(f"ended: the computer got busy while it ran (load {os.getloadavg()[0]:.0f})")
    finally:
        left = _left(process.pid, folder)
        _end(left)
        if process.poll() is None:
            process.communicate()
    if left - {process.pid}:
        raise AssertionError(f"the check left {len(left)} processes running; they were ended")
    return process.returncode, out, err
