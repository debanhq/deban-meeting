"""The switch that lets agents look up meetings, and what an agent is told to run.

The looking up itself is agent_mcp.py, which the agent starts. On a Mac it is
started through a small file in the data folder, which stays in its place when the
app is moved or updated: Deban writes it when the switch is turned on and again at
each start while it is on.
"""
import logging
import os
import pathlib
import shlex
import sys

from . import agent_mcp, config, identity
from .logging_setup import describe

log = logging.getLogger("agent")

SHOW_ON_WINDOWS = False  # until it has been tried on Windows

NAME = "deban"  # what the agent calls it
_BUNDLE = "/Contents/Resources/backend/"
# Where else the released app is usually found: tried when the one that wrote the file is gone.
_OTHER_PLACES = ("/Applications/Deban.app", "~/Applications/Deban.app",
                 "~/Library/Application Support/Deban-Orca/app/Deban.app")


def available():
    return sys.platform != "win32" or SHOW_ON_WINDOWS


def python():
    return sys.executable


def program():
    here = pathlib.Path(__file__)
    return str(here.with_name("agent_mcp" + here.suffix))  # .pyc in the app, .py from source


def launcher():
    return config.DATA_DIR / "mcp" / "deban-mcp"


def _passing(path):
    """A disk image, or the passing folder macOS runs a downloaded app from: gone later."""
    return path.startswith("/Volumes/") or "/AppTranslocation/" in path


def problem():
    """"move": the app is somewhere a command cannot lastingly point to."""
    if sys.platform != "win32" and (_passing(python()) or _passing(program())):
        return "move"
    return ""


def script():
    ours = (python(), program())
    places = [ours]
    if identity.DATA_FOLDER is None and all(_BUNDLE in path for path in ours):
        inside = [path[path.index(_BUNDLE):] for path in ours]
        for app in _OTHER_PLACES:
            other = tuple(os.path.expanduser(app) + rest for rest in inside)
            if other != ours:
                places.append(other)
    data = shlex.quote(str(config.DATA_DIR))
    return "\n".join([
        "#!/bin/sh",
        "# Written by Deban Meeting, which writes it again at each start while the switch in",
        "# Settings is on. It starts the program an agent looks up meetings with.",
        'run() { [ -x "$1" ] && [ -f "$2" ] && exec "$1" -I -S -B "$2" --data ' + data + "; }",
        *[f"run {shlex.quote(py)} {shlex.quote(prog)}" for py, prog in places],
        "echo 'Deban Meeting is not where it was. Open Deban Meeting once, then try again.' >&2",
        "exit 1",
        ""])


def write_launcher():
    """For the person alone to read, change and run; replaced in one step."""
    path = launcher()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    temp = path.with_name(path.name + ".new")
    temp.unlink(missing_ok=True)
    try:
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700), "w", encoding="utf-8") as handle:
            handle.write(script())
        os.chmod(temp, 0o700)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def commands():
    if sys.platform == "win32":
        # For PowerShell: "--" quoted, or its way of starting an npm command drops it;
        # Orca's one argument in single quotes, its double quotes escaped for the program.
        dashes = '"--"'
        run = f'"{python()}" -I -S -B "{program()}" --data "{config.DATA_DIR}"'
        one = "'" + run.replace("'", "''").replace('"', '\\"') + "'"
    else:
        dashes = "--"
        run = shlex.quote(str(launcher()))
        one = shlex.quote(run)
    return {"claude": f"claude mcp add -s user {NAME} {dashes} {run}",
            "codex": f"codex mcp add {NAME} {dashes} {run}",
            "orca": f"orca bot tools add {one} --name {NAME}"}


def state():
    """What Settings shows. Whether it is on is read as the program reads it."""
    on = available() and agent_mcp.switched_on(config.DATA_DIR)
    trouble = problem() if on else ""
    said = {"available": available(), "on": on, "problem": trouble,
            "commands": commands() if on and not trouble else {}}
    if said["commands"] and sys.platform == "win32":
        said["shell"] = "PowerShell"  # shown beside the buttons: what the commands are written for
    return said


def set_on(on):
    """Only Settings calls this. The file is written first: where it cannot be, the
    switch stays as it was."""
    if on and sys.platform != "win32" and not problem():
        write_launcher()
    config.update({agent_mcp.SWITCH: bool(on)})
    return state()


def refresh():
    """At each start: the app may have been moved or updated. Off, the file stays
    as it is, and the program it starts answers that it is off."""
    try:
        if sys.platform != "win32" and agent_mcp.switched_on(config.DATA_DIR) and not problem():
            write_launcher()
    except Exception as error:  # never in the way of Deban's start
        log.warning("the agent's starting file could not be written: %s", describe(error))
