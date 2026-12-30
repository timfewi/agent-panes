"""Exercise the installed Blood program with a private PTY and tmux socket."""

import contextlib
import json
import os
from pathlib import Path
import pty
import select
import shutil
import signal
import subprocess
import tempfile
import termios
import time

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(os.environ.get("AGENT_PANES_BIN", ROOT / "build/agent-panes")).resolve()
INTEGRATIONS = Path(os.environ.get("AGENT_PANES_BINDINGS", ROOT / "integrations"))
SHELL = shutil.which("bash")


def run(env, *args, cwd=None, check=True):
    return subprocess.run(
        args, check=check, cwd=cwd, env=env, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10,
    ).stdout


class Terminal:
    def __init__(self, env, *args, width=140, height=37):
        self.master, self.slave = pty.openpty()
        self.resize(width, height)
        self.initial_mode = termios.tcgetattr(self.slave)
        self.process = subprocess.Popen(
            args, stdin=self.slave, stdout=self.slave, stderr=self.slave, env=env,
        )

    def resize(self, width, height):
        termios.tcsetwinsize(self.slave, (height, width))

    def send(self, keys):
        os.write(self.master, keys)

    def until(self, text, timeout=4):
        deadline = time.monotonic() + timeout
        output = bytearray()
        while text not in output:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.master], [], [], max(0, left))[0]:
                raise AssertionError((text, self.process.poll(), bytes(output[-800:])))
            output.extend(os.read(self.master, 65536))
        return bytes(output)

    def finish(self):
        assert self.process.wait(timeout=4) == 0
        assert termios.tcgetattr(self.slave) == self.initial_mode

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        os.close(self.master)
        os.close(self.slave)


def terminal(*args, **kwargs):
    return contextlib.closing(Terminal(*args, **kwargs))


@contextlib.contextmanager
def fixture():
    with tempfile.TemporaryDirectory(prefix="panes-") as directory:
        home = Path(directory)
        root = home / "code"
        (home / "bin").mkdir()
        (home / "bin/agent-panes").symlink_to(BIN)
        # Bash supplies a real foreground process without launching any AI tool.
        for name in ("claude", "codex"):
            (home / "bin" / name).symlink_to(SHELL)
        root.mkdir()
        (home / ".claude/sessions").mkdir(parents=True)
        env = {
            "PATH": f"{home}/bin:{os.environ['PATH']}",
            "SHELL": SHELL, "HOME": str(home), "TERM": "xterm-256color",
            "HISTFILE": "/dev/null",
            "XDG_RUNTIME_DIR": str(home), "TMUX_TMPDIR": str(home), "LC_ALL": "C.UTF-8",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
        }
        if "TERMINFO_DIRS" in os.environ:
            env["TERMINFO_DIRS"] = os.environ["TERMINFO_DIRS"]
        repo = root / "alpha"
        worktree = root / "linked tree"
        run(env, "git", "init", "-q", "-b", "main", repo)
        (repo / "src").mkdir()
        file = repo / "src/hello.blood"
        file.write_text("before\n")
        run(env, "git", "add", "src", cwd=repo)
        run(env, "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "-qm", "base", cwd=repo)
        run(env, "git", "worktree", "add", "-qb", "feat/linked", worktree, cwd=repo)
        file.write_text("staged\n")
        run(env, "git", "add", "src", cwd=repo)
        file.write_text("edited\nsecond\n")
        (repo / ".env").write_text("never-render-this\n")
        (repo / "line\nbreak").touch()
        (repo / "unsafe\x1b[2Jname").touch()
        yield env, home, repo, worktree


@contextlib.contextmanager
def server(env, home, repo, worktree, count=2):
    def mux(*args, **kwargs):
        return run(env, "tmux", *args, **kwargs).strip()

    for i in range(count):
        options = ["-f", "/dev/null", "new-session", "-s", "test", "-x", "140", "-y", "37"] if not i else ["new-window", "-t", f"test:{i}"]
        path = worktree if i % 2 else repo / "src"
        command = home / "bin" / ("codex" if i % 2 else "claude")
        mux(*options, "-d", "-c", path, command, "--noprofile", "--norc")
    try:
        mux("set-option", "-g", "default-shell", SHELL)
        mux("set-option", "-g", "status", "off")
        for conf in ("tmux.conf", "tmux-extras.conf"):
            mux("source-file", INTEGRATIONS / conf)
        for _ in range(50):
            commands = mux("list-panes", "-a", "-F", "#{pane_current_command}").splitlines()
            if len(commands) == count and set(commands) <= {"claude", "codex"}:
                break
            time.sleep(.025)
        else:
            raise AssertionError(commands)
        yield mux
    finally:
        mux("kill-server", check=False)


def test_pty(env):
    for sig in (None, signal.SIGTERM):
        with terminal(env, BIN, "--demo", "--ascii") as t:
            t.until(b"README.md")
            t.send(b"p")
            t.until(b"diff --git")
            t.resize(80, 19)
            t.until(b"AGENTS")
            t.send(b"/agent-panes")
            t.until(b"1 / 1")
            t.send(b"\x1b")
            t.until(b"1 / 6")
            if sig:
                t.process.send_signal(sig)
            else:
                t.send(b"q")
            t.finish()
    print("ok  PTY navigation, resize, diff, search and restoration")


def test_workspace(env, home, repo, worktree, mux):
    rows = json.loads(run(env, BIN, "list", "--json"))
    assert [a["place"]["repo"] for a in rows] == ["alpha", "alpha"], rows
    assert rows[0]["cwd"] == str(repo / "src")
    assert rows[1]["place"]["tree"] == "linked tree"
    assert rows[1]["place"]["branch"] == "feat/linked"
    pid = rows[0]["foreground_pid"]
    assert pid > 0
    session = home / f".claude/sessions/{pid}.json"
    session.write_text(json.dumps(dict(pid=pid, status="waiting", statusUpdatedAt=int(time.time()*1000))))
    assert "INPUT" in run(env, BIN, "list")
    assert "INPUT" not in run(env, BIN, "list", "--no-activity")
    assert "INPUT" not in run(dict(env, AGENT_PANES_ACTIVITY="0"), BIN, "list")
    session.unlink()
    os.mkfifo(session)
    assert "UNKNOWN" in run(env, BIN, "list")
    session.unlink()

    # Previews must neither inherit Git redirections nor execute clean filters.
    run(env, "git", "config", "filter.fixture.clean", "touch FILTER_RAN", cwd=repo)
    (repo / ".gitattributes").write_text("*.blood filter=fixture\n")
    redirected = dict(env, GIT_DIR=str(worktree), GIT_WORK_TREE=str(worktree))
    screen = run(redirected, BIN, "--once", "--no-color", "--height", "50")
    assert "1 staged" in screen and "+2 -1" in screen, screen
    assert "unsafe [2Jname" in screen and "line break" in screen
    assert "\x1b" not in screen and "never-render-this" not in screen
    assert not (repo / "FILTER_RAN").exists()
    assert "Outside the code root" in run(env, BIN, "--once", "--root", worktree)
    with terminal(env, BIN, "--ascii") as t:
        t.until(b"hello.blood")
        t.send(b"p")
        patch = t.until(b"Untracked files")
        assert b"+edited" in patch and b"+staged" in patch and b"never-render-this" not in patch
        t.send(b"j")
        t.until(b"Clean working tree")
        t.send(b"q")
        t.finish()

    feed = home / "agents.json"
    feed.write_text(json.dumps(dict(updated_at=int(time.time()), agents=[
        dict(id="task", project="Build", agent="worker", pane_id="%0", pane_pid=rows[0]["target"]["pid"], questions=1)
    ])))
    linked = json.loads(run(env, BIN, "--controller", feed, "--json"))
    assert len(linked) == 2 and linked[0]["state"] == "INPUT" and linked[0]["cwd"] == ""
    assert "worker" not in run(env, BIN, "list")
    assert "worker" in run(dict(env, AGENT_PANES_CONTROLLER=str(feed)), BIN, "list")
    feed.chmod(0o666)
    assert "worker" not in run(env, BIN, "list", "--controller", feed)
    assert len(json.loads(run(env, BIN, "repos", "--all", "--json"))) == 2
    print("ok  Git worktrees, diff boundaries, status, controller and isolation")


def test_status(env, mux):
    # The workspace ignores the screen. The opt-in tmux status uses it.
    mux("send-keys", "-t", "%0", "echo 'Esc to interrupt'", "Enter")
    mux("send-keys", "-t", "%1", "echo 'Enter to confirm'", "Enter")
    for _ in range(50):
        value = run(env, BIN, "status", "--session", "$0")
        if "IN:1" in value and "RUN:1" in value:
            break
        time.sleep(.025)
    else:
        raise AssertionError(value)
    assert all(row["state"] == "UNKNOWN" for row in json.loads(run(env, BIN, "list", "--json")))
    assert run(env, BIN, "list", "--agents", "helper").count("alpha") >= 2
    print("ok  tmux batched status and workspace isolation")


def test_refresh(env, home, worktree):
    # Delay only the second list-panes. The picker should still accept input.
    real_tmux = shutil.which("tmux")
    helper = home / "bin/tmux"
    helper.write_text(
        f"#!{SHELL}\n"
        'if [[ $1 == list-panes && -f $HOME/stall ]]; then\n'
        '    touch "$HOME/waiting"\n'
        '    sleep 1\n'
        'fi\n'
        f'exec "{real_tmux}" "$@"\n'
    )
    helper.chmod(0o700)
    try:
        with terminal(env, BIN, "--ascii") as t:
            t.until(b"hello.blood")
            (home / "stall").touch()
            t.send(b"\x12")
            for _ in range(100):
                if (home / "waiting").exists():
                    break
                time.sleep(.01)
            assert (home / "waiting").exists()
            t.send(b"j")
            t.until(str(worktree).encode(), timeout=.6)
            (home / "stall").unlink()
            t.send(b"q")
            t.finish()
    finally:
        helper.unlink()
    print("ok  navigation during a delayed tmux refresh")


def test_cancel_git(env, home, repo):
    real_git = shutil.which("git")
    helper = home / "bin/git"
    helper.write_text(
        f"#!{SHELL}\n"
        'home=${0%/bin/git}\n'
        'for arg in "$@"; do\n'
        '    if [[ $arg == "$home/code/alpha" ]]; then\n'
        '        printf "%d" "$$" > "$home/slow-pid"\n'
        '        exec sleep 4\n'
        '    fi\n'
        'done\n'
        f'exec "{real_git}" "$@"\n'
    )
    helper.chmod(0o700)
    started = home / "slow-pid"

    def wait_for_git():
        for _ in range(120):
            if started.exists() and started.stat().st_size:
                pid = int(started.read_text())
                started.unlink()
                return pid
            time.sleep(.005)
        raise AssertionError(f"Git was never invoked for {repo}")

    try:
        with terminal(env, BIN, "--ascii") as t:
            pid = wait_for_git()
            t.send(b"j")
            t.until(b"Clean working tree", timeout=.8)
            assert not Path(f"/proc/{pid}").exists()
            t.send(b"k")
            pid = wait_for_git()
            start = time.monotonic()
            t.send(b"q")
            t.finish()
            elapsed = time.monotonic() - start
            assert elapsed < .8, elapsed
            assert not Path(f"/proc/{pid}").exists()
    finally:
        helper.unlink()
    print(f"ok  obsolete Git cancelled, picker closed in {elapsed * 1000:.1f} ms")


def test_bindings(env, mux, repo):
    def active():
        return mux("display-message", "-p", "-t", "test:", "#{pane_id}")

    with terminal(env, "tmux", "attach-session", "-t", "test") as client:
        client.until(b"claude")
        client.send(b"\x02a")
        client.until(b"AGENTS")
        client.send(b"j")
        client.until(b"Clean working tree")
        client.send(b"\r")
        client.until(b"codex")
        assert active() == "%1"
        client.send(b"\x02A")
        client.until(b"claude")
        assert active() == "%0"
        client.send(b"\x02w")
        client.until(b"PANES")
        client.send(b"q")
        client.until(b"claude")
        client.send(b"\x02e")
        client.until(b"CHANGED")
        client.send(b"\r")
        for _ in range(50):
            if active() not in ("%0", "%1"):
                break
            time.sleep(.04)
        assert active() not in ("%0", "%1")
        assert Path(mux("display-message", "-p", "-t", "test:", "#{pane_current_path}")) == repo
        client.send(b"\x02d")
        client.process.wait(timeout=3)
    print("ok  tmux shortcuts, jump, cycle and repository window")


def test_focus_identity(env, home, worktree, mux):
    with terminal(env, "tmux", "attach-session", "-t", "test") as client:
        client.until(b"claude")
        client.send(b"\x02a")
        client.until(b"AGENTS")
        client.send(b"j")
        client.until(b"Clean working tree")
        before = mux("display-message", "-t", "%1", "-p", "#{pane_pid}")
        mux("send-keys", "-t", "%1", "claude --noprofile --norc", "Enter")
        for _ in range(50):
            if mux("display-message", "-t", "%1", "-p", "#{pane_current_command}") == "claude":
                break
            time.sleep(.01)
        else:
            raise AssertionError("Foreground command did not change")
        assert mux("display-message", "-t", "%1", "-p", "#{pane_pid}") == before
        client.send(b"\r")
        client.until(b"Target unavailable")
        client.send(b"q")
        client.until(b"claude")
        print("ok  replaced process never focused")
        mux("new-session", "-d", "-s", "second-session", "-c", worktree,
            home / "bin/codex", "--noprofile", "--norc")
        for _ in range(50):
            if mux("display-message", "-t", "second-session:", "-p", "#{pane_current_command}") == "codex":
                break
            time.sleep(.01)
        else:
            raise AssertionError("Second session did not start")
        client.send(b"\x02a")
        client.until(b"AGENTS")
        client.send(b"/second-session\r")
        client.until(b"codex")
        for _ in range(50):
            if mux("list-clients", "-F", "#{client_session}") == "second-session":
                break
            time.sleep(.01)
        assert mux("list-clients", "-F", "#{client_session}") == "second-session"
        print("ok  cross-session search and jump")
        client.send(b"\x02d")
        client.process.wait(timeout=3)


if __name__ == "__main__":
    with fixture() as data:
        env, home, repo, worktree = data
        test_pty(env)
        with server(*data) as mux:
            test_workspace(*data, mux)
            test_status(env, mux)
            test_refresh(env, home, worktree)
            test_cancel_git(env, home, repo)
            test_bindings(env, mux, repo)
    with fixture() as data, server(*data) as mux:
        env, home, _, worktree = data
        test_focus_identity(env, home, worktree, mux)
