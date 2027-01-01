"""Exercise the shipped launch arguments in an isolated Kitty instance on Xvfb."""

import contextlib
import os
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time

from terminals import INTEGRATIONS, fixture, run


def wait_for(predicate, seconds=4):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if predicate():
                return
        except subprocess.CalledProcessError:
            pass
        time.sleep(.04)
    raise AssertionError(f"Timed out waiting for {predicate}")


@contextlib.contextmanager
def process(env, *args, **kwargs):
    child = subprocess.Popen(args, env=env, stderr=subprocess.DEVNULL, **kwargs)
    try:
        yield child
    finally:
        child.terminate()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def overlay_test(env, home, repo, worktree):
    address = f"unix:{home}/socket"
    exe = shutil.which("kitty")
    server = [
        exe, "-c", "NONE", "-o", "linux_display_server=x11",
        "-o", "allow_remote_control=socket-only", "--listen-on", address,
        "--directory", repo / "src", home / "bin/claude", "--noprofile", "--norc",
    ]
    # The driver has a private socket. The overlay gets only the permissions
    # declared in the integration files. Its own requests go over its TTY.
    def remote(*args):
        return run(env, "kitten", "@", "--to", address, *args).strip()

    def windows():
        return [w for osw in json.loads(remote("ls")) for tab in osw["tabs"] for w in tab["windows"]]

    def active_tab():
        return next(tab for osw in json.loads(remote("ls")) for tab in osw["tabs"] if tab["is_active"])

    def launch(view, origin):
        for file in ("kitty.conf", "kitty-extras.conf"):
            for line in (INTEGRATIONS / file).read_text().splitlines():
                words = shlex.split(line)
                if not words or words[0] != "map" or view not in words:
                    continue
                args = [str(origin) if x == "@active-kitty-window-id" else x for x in words[2:]]
                return int(remote(*args))
        raise AssertionError(view)

    with process(env, *server):
        wait_for(lambda: (home / "socket").exists() and len(windows()) == 1)
        first = windows()[0]["id"]
        second = int(remote("launch", "--type=tab", "--cwd", worktree, home / "bin/codex", "--noprofile", "--norc"))
        wait_for(lambda: len(windows()) == 2)
        overlay = launch("workspace", second)
        display = lambda: remote("get-text", "--match", f"id:{overlay}")
        wait_for(lambda: "hello.blood" in display())
        assert "alpha" in display() and "codex" in display() and "claude" in display()
        remote("send-key", "--match", f"id:{overlay}", "enter")
        wait_for(lambda: len(windows()) == 2 and active_tab()["windows"][0]["id"] == first)
        launch("next", first)
        wait_for(lambda: len(windows()) == 2 and active_tab()["windows"][0]["id"] == second)
        overlay = launch("open", second)
        wait_for(lambda: "PANES" in display() and "Live" in display() and "SCREEN" in display())
        assert "2 total" in display()
        for i in range(6):
            remote("send-key", "--match", f"id:{overlay}", "ctrl+r", "j" if i % 2 == 0 else "k")
            expected = "2 / 2" if i % 2 == 0 else "1 / 2"
            wait_for(lambda: expected in display())
        remote("send-key", "--match", f"id:{overlay}", "q")
        wait_for(lambda: len(windows()) == 2)
        overlay = launch("repos", second)
        wait_for(lambda: "CHANGED" in display())
        remote("send-key", "--match", f"id:{overlay}", "enter")
        wait_for(lambda: len(windows()) == 3 and active_tab()["windows"][0]["id"] != second)
        assert Path(active_tab()["windows"][0]["cwd"]) == worktree
        print("ok  Kitty overlay, jump, cycle, live preview and new tab")

        keys = lambda *names: remote("send-key", "--match", f"id:{overlay}", *names)
        text = lambda value: remote("send-text", "--match", f"id:{overlay}", value)
        overlay = launch("workspace", second)
        wait_for(lambda: "hello.blood" in display())
        keys("n")
        wait_for(lambda: "New worktree in alpha" in display())
        text("fix/login")
        wait_for(lambda: "fix-login" in display())
        keys("enter")
        path = repo.parent / ".worktrees/alpha/fix-login"
        wait_for(lambda: len(windows()) == 4 and Path(active_tab()["windows"][0]["cwd"]) == path)
        created = active_tab()["windows"][0]
        assert any("claude" in " ".join(p["cmdline"]) for p in created["foreground_processes"]), created

        overlay = launch("workspace", second)
        wait_for(lambda: "fix-login" in display())
        keys("/")
        text(str(path))
        wait_for(lambda: "1 / 1" in display())
        keys("tab")
        keys("d")
        wait_for(lambda: "Close 1 pane: claude" in display() and "Delete branch fix/login" in display())
        keys("p", "b")
        wait_for(lambda: "[x] p" in display() and "[x] b" in display())
        text("D")
        wait_for(lambda: "Deleted worktree fix-login" in display())
        assert not path.exists()
        wait_for(lambda: created["id"] not in [w["id"] for w in windows()])
        keys("q")
        wait_for(lambda: len(windows()) == 3)
        print("ok  Kitty worktree with an agent, deletion and closed tab")

        relay = f"import pty; pty.spawn([{str(home / 'bin/codex')!r}, '--noprofile', '--norc'])"
        inner = int(remote("launch", "--type=tab", "--cwd", worktree, sys.executable, "-c", relay))
        wait_for(lambda: len(windows()) == 4)
        overlay = launch("workspace", first)
        wait_for(lambda: "3 total" in display())
        keys("/")
        text(f".{inner}")
        wait_for(lambda: "1 / 1" in display() and "codex" in display())
        keys("enter")
        wait_for(lambda: len(windows()) == 4 and active_tab()["windows"][0]["id"] == inner)
        print("ok  Kitty agent in an inner terminal")


if __name__ == "__main__":
    with fixture() as data:
        env, home, repo, worktree = data
        for key in ("XDG_DATA_DIRS", "FONTCONFIG_FILE", "LIBGL_DRIVERS_PATH", "LD_LIBRARY_PATH"):
            if key in os.environ:
                env[key] = os.environ[key]
        env["LIBGL_ALWAYS_SOFTWARE"] = "1"
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={home}/no-bus"
        with process(env, "Xvfb", "-displayfd", "1", "-nolisten", "tcp", "-screen", "0", "1200x800x24",
                     stdout=subprocess.PIPE) as display:
            number = display.stdout.readline().strip().decode()
            assert number.isdecimal()
            env["DISPLAY"] = f":{number}"
            overlay_test(env, home, repo, worktree)
