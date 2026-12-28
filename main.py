import logging
import os
import signal
import socket
import sys
import threading
import time

from app import access, config, disk_room, localization, shell, upgrade_backup
from app.logging_setup import remove_old_logs, setup


def from_the_shell():
    """A desktop shell sends three values down a pipe: a one-time launch code, a
    value to answer its health check with, and a key that only reads whether it
    should ask before quitting. Not on the command line or in the environment,
    where other programs could look, and never in a file. The pipe then stays
    open, and what comes next on it is the word to quit."""
    if os.environ.get("MC_OPEN_CODE_STDIN") != "1":
        return False
    access.add_code(shell.read_line())
    access.set_instance(shell.read_line())
    access.set_shell_key(shell.read_line())
    return True


def show_link(port, link_file):
    """Run from source: show the one-time link in the terminal, or put it in a
    file only you can read when there is no terminal."""

    def link():
        return f"http://127.0.0.1:{port}/open?code={access.add_code()}"

    message = localization.message("open_link")
    if sys.stdout and sys.stdout.isatty():
        print(message % link(), flush=True)

        def another():
            for _ in sys.stdin:   # Enter gives a link for one more browser
                print(message % link(), flush=True)

        if sys.stdin and sys.stdin.isatty():
            threading.Thread(target=another, daemon=True).start()
        return
    link_file.unlink(missing_ok=True)
    with os.fdopen(os.open(link_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
        handle.write(link() + "\n")
    print(localization.message("open_link_file") % link_file, flush=True)


def main():
    config.ensure_dirs()
    # The app may say the plugin asked for Deban before the connector can be used.
    ready, asked, opened = threading.Event(), threading.Event(), threading.Event()
    sound = []  # the app's lines about recording sound, the last one counts
    for_plugin = os.environ.get("MC_ORCA") == "1"

    def plugin_asked():
        asked.set()
        if ready.is_set():
            from app.connector import connector
            connector.asked_for()

    def person_opened():
        opened.set()
        if ready.is_set():
            from app.connector import connector
            connector.lifecycle.person_opened()

    def end_asked():
        if ready.is_set():
            from app.connector import connector
            connector.end_from_menu()

    def resume_asked():
        if ready.is_set():
            from app.connector import connector
            connector.resume_from_menu()

    def sound_said(line):
        sound.append(line)  # what was said before the service was up is taken then
        if ready.is_set():
            from app.connector import connector
            connector.sound_is(line)

    def still_said():
        if ready.is_set():
            from app.connector import connector
            connector.still_there_from_menu()

    def fault_seen():
        if ready.is_set():
            from app.connector import connector
            connector.fault_seen()

    told_of_waiting = []

    def waiting_for_the_data(stage):
        """An earlier run is still writing, and this one has nothing to show for it but a page
        in a window that may never come. Started for the plugin, it notes that beside the
        pairing files, where the plugin looks when nothing answers it, and after a while the
        menu bar and a notification say a recording is still to be written."""
        if not for_plugin:
            return
        from app.connector import pair_dir
        mark = pair_dir().parent / "waiting"
        try:
            if stage == "began":
                mark.parent.mkdir(parents=True, exist_ok=True)
                mark.write_text(str(os.getpid()))
            elif stage == "over":
                mark.unlink(missing_ok=True)
        except OSError as failed:
            logging.getLogger("server").warning("could not note the wait: %s", failed.strerror)
        if os.environ.get("MC_SHELL_WINDOW") != "1":
            return
        if stage == "long":
            told_of_waiting.append(True)
            shell.tell_app("fault-held-" + shell.said_in())
        elif stage == "over" and told_of_waiting:
            shell.tell_app("fault-none")

    # Read before anything waits for the quit word on the same pipe, and before
    # waiting for the data: the page shown while waiting needs the health value.
    desktop = from_the_shell()
    from app.instance import InstanceLock
    instance = InstanceLock(config.DATA_DIR)
    running = []  # the pipeline, once it can be recording
    if shell.from_app():
        def quit_now():
            for pipeline in running:
                pipeline.shutdown()
                if pipeline.unattended and pipeline.only_in_memory():
                    # Nobody asked for this end. The port for connected apps is given up, so that
                    # the next start runs, waits for the data and says why.
                    from app.connector import connector
                    connector.close()
                    pipeline.keep_until_written()
            # What matters is on disk. Closing connections and unloading the speech
            # libraries would only keep the person waiting.
            logging.shutdown()
            os._exit(0)

        def hurry():
            for pipeline in running:
                pipeline.hurry()

        def vanished():
            for pipeline in running:
                pipeline.app_vanished()

        shell.when_told_to_quit(quit_now, hurry, vanished, plugin_asked, person_opened, end_asked, still_said,
                                sound_said, fault_seen, resume_asked)
        shell.acquire_when_free(instance, waiting_for_the_data)
    elif not instance.acquire():
        setup().error("Deban is already using this data directory.")
        sys.exit(1)
    # A run stopped while writing its last recording may have left the database's
    # room held back on a full disk, where the database cannot even be opened. With
    # the lock held it is nobody's, and nothing has opened the database yet.
    disk_room.give_back()
    # Before anything changes an earlier version's data, a copy of it is made, and
    # the logs stay until there is one. Both with the lock held: no other instance
    # is writing.
    if upgrade_backup.needed():
        upgrade_backup.wait()
    else:
        remove_old_logs()
    log = setup()
    cfg = config.load()
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", cfg["port"])) == 0:
            log.error(localization.message("port_in_use"), cfg["port"])
            sys.exit(1)
    from app.pipeline import pipeline
    from app.server import app, finish_from_a_terminal
    import uvicorn
    running.append(pipeline)
    link_file = config.DATA_DIR / "open-link.txt"

    def remove_link_and_end(signum, _frame):
        # After shutting down, uvicorn raises the signal again and the default
        # action ends the process before the clean-up below. Take the link file
        # away first, then end the same way.
        link_file.unlink(missing_ok=True)
        signal.signal(signum, signal.SIG_DFL)
        signal.raise_signal(signum)

    if not desktop:
        signal.signal(signal.SIGTERM, remove_link_and_end)
    # Started by the plugin, the speech model is fetched only once a click asks for it.
    pipeline.downloads_held = for_plugin and not opened.is_set()
    pipeline.boot()
    from app.connector import connector
    connector.lifecycle.for_plugin = for_plugin
    ready.set()
    # Shut unless the plugin started Deban, or an app is already connected.
    connector.start_if_wanted(background=for_plugin)
    if asked.is_set():
        connector.asked_for()
    if sound:
        connector.sound_is(sound[-1])
    if opened.is_set():
        connector.lifecycle.person_opened()
    log.info("http://127.0.0.1:%s", cfg["port"])
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cfg["port"], log_level="warning",
                                           access_log=False, timeout_graceful_shutdown=3, log_config=None))

    def announce():
        # Only once the port is ours: a link followed earlier could reach
        # another program that took the port first.
        while not server.started:
            if server.should_exit:
                return
            time.sleep(0.05)
        show_link(cfg["port"], link_file)

    if not desktop:
        threading.Thread(target=announce, daemon=True).start()
    try:
        server.run()
    finally:
        # Two quick Ctrl+C make uvicorn leave out its own shutdown.
        if not shell.from_app() and not pipeline.quitting:
            finish_from_a_terminal()
        link_file.unlink(missing_ok=True)
        instance.release()


if __name__ == "__main__":
    main()
