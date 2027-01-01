"""Exercise the installed Blood program with a private PTY and tmux socket."""

import contextlib
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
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


def plain(output):
    return re.sub(rb"\x1b\[[0-9;]*m", b"", output)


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
        # Login files can reset PATH and would then start a real AI client.
        mux("set-option", "-g", "default-command", f"exec {SHELL} --noprofile --norc")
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
            t.until(b"Browse agents in tmux")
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
        patch = plain(t.until(b"New files are listed by name"))
        assert b" + edited" in patch and b" + staged" in patch and b"never-render-this" not in patch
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


def test_files(env):
    with terminal(env, BIN, "--ascii") as t:
        t.until(b"hello.blood")
        t.send(b"\t")
        t.until(b"FILES 1/")
        t.send(b"/.env")
        t.until(b"Press Enter to show its contents")
        t.send(b"\r")
        t.send(b"\x1b[C")
        assert b"never-render-this" not in t.until(b"Enter Show contents")
        t.send(b"\r")
        assert b" + never-render-this" in plain(t.until(b"never-render-this"))
        t.send(b"\x1b")
        t.until(b"FILES 1/1")
        t.send(b"\x1b")
        t.until(b"hello.blood")
        t.send(b"/hello\r\r")
        diff = plain(t.until(b"second"))
        assert b"DIFF" in diff and b"edited" in diff
        t.send(b"\x1b")
        t.until(b"FILES")
        t.send(b"q")
        t.finish()
    print("ok  file focus, file search and new files behind Enter")


def test_large_diff(env, repo):
    big = repo / "a-large.txt"
    big.write_text("".join(f"{i} before\n" for i in range(30000)))
    run(env, "git", "add", big, cwd=repo)
    run(env, "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "large", "--", big, cwd=repo)
    big.write_text("".join(f"{i} after\n" for i in range(30000)))
    with terminal(env, BIN, "repos", "--all", "--ascii") as t:
        t.until(b"alpha")
        t.send(b"/" + str(repo).encode() + b"\t")
        t.until(b"a-large.txt")
        t.send(b"\t")
        t.until(b"FILES 1/")
        t.send(b"/hello\r\r")
        diff = plain(t.until(b"second"))
        assert b" + edited" in diff
        t.send(b"q")
        t.finish()
    run(env, "git", "checkout", "-q", "--", big, cwd=repo)
    print("ok  single file behind a truncated diff")


def test_delete_agent(env, worktree):
    with terminal(env, BIN, "--ascii") as t:
        t.until(b"linked tree")
        delete_row(t, worktree)
        dialog = plain(t.until(b"D Delete anyway"))
        assert b"codex is open here" in dialog and b"feat/linked" in dialog, dialog
        t.send(b"D")
        t.until(b"Deleted worktree linked tree")
        t.until(b"no longer exists")
        assert not worktree.exists()
        t.send(b"q")
        t.finish()
    print("ok  worktree deletion below an open agent")


def delete_row(t, path):
    """Filter for the path, leave the search field and ask for deletion."""
    t.send(b"/" + str(path).encode())
    t.until(b"1 / 1")
    t.send(b"\t")
    t.send(b"d")


def test_delete(env, home, repo):
    git = lambda *args, cwd=repo: run(
        env, "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args, cwd=cwd)
    exclude = repo / ".git/info/exclude"
    exclude.write_text("secret.local\n")

    def add(name, *args):
        path = repo.parent / name
        git("worktree", "add", "-q", *args, path)
        return path

    spare = add("spare", "-bfeat/spare")
    (spare / "secret.local").write_text("local")
    dirty = add("dirty", "-bfeat/dirty")
    (dirty / "notes.md").write_text("unsaved")
    late = add("late", "-bfeat/late")
    locked = add("locked", "-bfeat/locked")
    git("worktree", "lock", "--reason", "on a stick", locked)
    orphan = add("orphan", "--detach")
    git("commit", "-q", "--allow-empty", "-m", "orphan", cwd=orphan)
    git("update-ref", "refs/worktree/kept", "HEAD", cwd=orphan)
    left = add("left", "--detach")
    git("commit", "-q", "--allow-empty", "-m", "left behind", cwd=left)
    git("checkout", "-q", "--detach", "main", cwd=left)
    # Only the history still knows a conflict that was solved before an abort.
    paused = add("paused", "-bfeat/paused")
    for number in range(2):
        (paused / "src/hello.blood").write_text(f"feature {number}")
        git("commit", "-qam", f"feature {number}", cwd=paused)
    clash = add("clash", "--detach")
    (clash / "src/hello.blood").write_text("other")
    git("commit", "-qam", "other", cwd=clash)
    git("branch", "other", "HEAD", cwd=clash)
    rebase = lambda *args: subprocess.run(
        ["git", "-c", "core.editor=true", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "rebase", *args],
        cwd=paused, env=env, capture_output=True).returncode
    assert rebase("other")
    (paused / "src/hello.blood").write_text("solved by hand")
    git("add", "-A", cwd=paused)
    assert rebase("--continue") and not rebase("--abort")
    gone = add("gone", "-bfeat/gone")
    git("update-index", "--assume-unchanged", "src/hello.blood", cwd=gone)
    (gone / "src/hello.blood").unlink()
    unseen = add("unseen", "-bfeat/unseen")
    git("update-index", "--assume-unchanged", "src/hello.blood", cwd=unseen)
    (unseen / "src/hello.blood").write_text("edited")
    used = add("used", "-bfeat/used")
    (home / "bin/gemini").symlink_to(SHELL)
    guest = subprocess.Popen([home / "bin/gemini"], cwd=used, env=env, stdin=subprocess.PIPE)
    # Linux cuts long names, and Nix wrappers only keep the name as an argument.
    cut, wrapped = add("cut", "-bfeat/cut"), add("wrapped", "-bfeat/wrapped")
    (home / "bin/custom-office-agent").symlink_to(SHELL)
    guests = [
        subprocess.Popen([home / "bin/custom-office-agent"], cwd=cut, env=env, stdin=subprocess.PIPE),
        subprocess.Popen(["claude", "-c", "read"], executable=SHELL, cwd=wrapped, env=env, stdin=subprocess.PIPE),
    ]
    env = dict(env, AGENT_PANES_AGENTS="custom-office-agent")

    try:
        for path, key, warning in (
            (spare, b"y", b"secret.local"),
            (dirty, b"D", b"notes.md"),
            (orphan, b"D", b"1 commit that is not on any branch"),
            (left, b"D", b"1 commit that is not on any branch"),
            (paused, b"D", b"not on any branch"),
            (gone, b"D", b"told to skip will be lost: src/hello.blood"),
            (unseen, b"D", b"told to skip will be lost: src/hello.blood"),
            (used, b"D", b"gemini is open here"),
            (cut, b"D", b"custom-office-agent is open here"),
            (wrapped, b"D", b"claude is open here"),
        ):
            with terminal(env, BIN, "repos", "--all", "--ascii", "--root", path.parent) as t:
                t.until(path.name.encode())
                delete_row(t, path)
                dialog = plain(t.until(b"n Cancel"))
                while warning not in dialog:
                    dialog += plain(t.until(b"n Cancel"))
                t.send(b"D" if key == b"y" else b"y")
                t.send(b"\r")
                time.sleep(.2)
                assert path.exists(), path
                t.send(key)
                t.until(b"Deleted worktree")
                assert not path.exists(), path
                t.send(b"q")
                t.finish()
            assert str(path) not in git("worktree", "list", "--porcelain")
        for name in ("spare", "dirty", "used"):
            assert f"feat/{name}" in git("branch", "--list", f"feat/{name}")

        # Files that appear while the dialog is open must be confirmed again.
        for name in ("secret.local", "surprise.md"):
            with terminal(env, BIN, "repos", "--all", "--ascii") as t:
                t.until(b"late")
                delete_row(t, late)
                t.until(b"y Delete")
                (late / name).write_text("new")
                t.send(b"y")
                t.until(b"Something changed")
                t.send(b"n")
                t.send(b"q")
                t.finish()
            assert (late / name).exists()

        # Ignored directories can hide a second worktree from git status.
        outer = add("outer", "-bfeat/outer")
        inner = add("outer/secret.local", "-bfeat/inner")
        for path, reason in ((locked, b"on a stick"), (outer, b"Contains another worktree")):
            with terminal(env, BIN, "repos", "--all", "--ascii") as t:
                t.until(path.name.encode())
                t.send(b"/feat/" + path.name.encode())
                t.until(b"1 / 1")
                t.send(b"\t")
                t.send(b"d")
                t.until(reason)
                t.send(b"yD")
                t.send(b"n")
                t.send(b"q")
                t.finish()
            assert path.exists()
        assert inner.exists()

        with terminal(env, BIN, "repos", "--all", "--ascii") as t:
            t.until(b"alpha")
            delete_row(t, repo)
            t.until(b"Only linked worktrees")
            t.send(b"q")
            t.finish()
        assert repo.exists()

        # A confirmed deletion finishes even if the picker is closed at once.
        (late / "surprise.md").unlink()
        with terminal(env, BIN, "repos", "--all", "--ascii") as t:
            t.until(b"late")
            delete_row(t, late)
            t.until(b"y Delete")
            t.send(b"y")
            t.send(b"\x03")
            t.finish()
        assert not late.exists()
    finally:
        for process in (guest, *guests):
            process.stdin.close()
            process.wait(timeout=3)
    git("worktree", "unlock", locked)
    git("worktree", "remove", locked)
    print("ok  worktree deletion, warnings, recheck, lock and main checkout")


def commit(env, cwd, message, *paths):
    if paths:
        run(env, "git", "add", *paths, cwd=cwd)
    run(env, "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "commit", "-q", "--allow-empty", "-m", message, cwd=cwd)


def read(path):
    try:
        return path.read_text()
    except OSError:
        return ""


def wait_for(check, message):
    for _ in range(100):
        value = check()
        if value:
            return value
        time.sleep(.04)
    raise AssertionError(message)


def test_branch(env, repo):
    path = repo.parent / "done"
    name = "größe\tresult.txt"
    run(env, "git", "worktree", "add", "-qb", "feat/done", path, cwd=repo)
    (path / name).write_text("finished work\n")
    commit(env, path, "Finish the work", name)
    commit(env, repo, "Move main forward")
    with terminal(env, BIN, "repos", "--all", "--ascii", "--root", path) as t:
        t.until(b"done")
        t.send(b"\x1b[B")
        screen = plain(t.until(b"finished work"))
        assert b"1 commit ahead of main" in screen and b"Finish the work" in screen, screen
        assert b"against main" in screen and "größe result.txt".encode() in screen, screen
        t.send(b"b")
        t.until(b"b Branch diff")
        t.send(b"b")
        t.until(b"finished work")
        (path / name).write_text("finished work\nunsaved line\n")
        t.send(b"b")
        t.until(b"unsaved line")
        t.send(b"b")
        t.until(b"against main")
        t.send(b"\t\r")
        screen = plain(t.until(b"finished work"))
        assert b"unsaved line" not in screen, screen
        t.send(b"q")
        t.finish()
    # The index drops the file and the working tree keeps it, so Git lists it twice.
    run(env, "git", "rm", "-q", "--cached", name, cwd=path)
    (path / name).write_text("only on disk\n")
    with terminal(env, BIN, "repos", "--all", "--ascii", "--root", path) as t:
        t.until("größe result.txt".encode())
        t.send(b"\t")
        t.until(b"FILES 1/2")
        t.send(b"j")
        t.until(b"Press Enter to show its contents")
        t.send(b"\r")
        t.until(b"only on disk")
        t.send(b"q")
        t.finish()
    run(env, "git", "worktree", "remove", "--force", path, cwd=repo)
    print("ok  branch diff for committed work and switching to the working tree")


def test_create(env, home, repo, mux):
    windows = lambda: set(mux("list-panes", "-a", "-F", "#{pane_id}").splitlines())
    before = windows()
    path = repo.parent / ".worktrees/alpha/fix-login"
    with terminal(env, BIN, "--ascii") as t:
        t.until(b"hello.blood")
        t.send(b"n")
        t.until(b"New worktree in alpha")
        t.send(b"\r")
        t.until(b"Type a branch name")
        t.send(b"feat/linked\r")
        t.until(b"already exists")
        (home / "elsewhere").mkdir()
        (repo.parent / ".worktrees").symlink_to(home / "elsewhere")
        t.send(b"\x15fix/login\r")
        t.until(b"leads outside the code root")
        assert windows() == before and not list((home / "elsewhere").iterdir())
        (repo.parent / ".worktrees").unlink()
        t.send(b"\t")
        t.until(b"codex")
        t.send(b"\r")
        t.finish()
    pane, = windows() - before
    describe = lambda field: mux("display-message", "-p", "-t", pane, field)
    wait_for(lambda: describe("#{pane_current_command}") == "codex", "The agent did not start")
    assert describe("#{pane_current_path}") == str(path)
    assert run(env, "git", "branch", "--show-current", cwd=path).strip() == "fix/login"
    assert run(env, "git", "rev-parse", "HEAD", cwd=path) == run(env, "git", "rev-parse", "main", cwd=repo)
    print("ok  new worktree with an agent in its own window")
    return path, pane


def test_cleanup(env, repo, path, pane, mux):
    """Delete the worktree together with its pane and the merged branch."""
    commit(env, path, "Ready")
    for merged in (False, True):
        if merged:
            run(env, "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "merge", "-q", "--no-edit", "fix/login", cwd=repo)
        with terminal(env, BIN, "--ascii") as t:
            t.until(b"fix-login")
            delete_row(t, path)
            dialog = plain(t.until(b"D Delete anyway"))
            assert b"[ ] p  Close 1 pane: codex" in dialog, dialog
            if not merged:
                assert b"Delete branch" not in dialog and b"1 commit ahead of main" in dialog, dialog
                t.send(b"bn")
                t.send(b"q")
            else:
                assert b"[ ] b  Delete branch fix/login, merged into main" in dialog, dialog
                t.send(b"pb")
                dialog = plain(t.until(b"[x] b"))
                t.send(b"D")
                message = plain(t.until(b"Closed 1 pane"))
                assert b"Branch fix/login deleted, was" in message, message
                t.send(b"q")
            t.finish()
        assert path.exists() != merged
        assert bool(run(env, "git", "branch", "--list", "fix/login", cwd=repo)) != merged
    assert pane not in mux("list-panes", "-a", "-F", "#{pane_id}").splitlines()
    print("ok  closing panes and deleting a merged branch with the worktree")


def test_last_pane(env, home, worktree, mux):
    """A session must survive when its only pane belongs to the worktree."""
    mux("new-session", "-d", "-s", "only", "-c", worktree, home / "bin/codex", "--noprofile", "--norc")
    with terminal(env, BIN, "repos", "--all", "--ascii") as t:
        t.until(b"linked tree")
        delete_row(t, worktree)
        dialog = plain(t.until(b"D Delete anyway"))
        assert b"stays open to keep session only alive" in dialog, dialog
        assert b"Close 1 pane: codex" in dialog, dialog
        t.send(b"nq")
        t.finish()
    mux("kill-session", "-t", "only")
    print("ok  last pane of a session is never closed")


def test_nested(env, repo):
    """Repositories that git status does not mention must stop a deletion."""
    (repo / ".git/info/exclude").write_text("hidden/\n")

    def add(name):
        path = repo.parent / name
        run(env, "git", "worktree", "add", "-qb", f"feat/{name}", path, cwd=repo)
        return path

    clone, bare, module, bytes_name = add("clone"), add("bare"), add("module"), add("bytes")
    run(env, "git", "init", "-q", "--bare", os.fsencode(bytes_name) + b"/hidden/caf\xe9/store")
    run(env, "git", "init", "-q", clone / "hidden/deep/project")
    run(env, "git", "init", "-q", "--bare", bare / "hidden/store")
    commit_id = run(env, "git", "rev-parse", "HEAD", cwd=repo).strip()
    run(env, "git", "update-index", "--add", "--cacheinfo", f"160000,{commit_id},library", cwd=module)
    skipped = os.fsencode(add("skipped"))
    with open(skipped + b"/caf\xe9", "w") as file:
        file.write("before")
    commit(env, skipped, "Add a name that is not UTF-8", ".")
    run(env, "git", "update-index", "--assume-unchanged", b"caf\xe9", cwd=skipped)
    with open(skipped + b"/caf\xe9", "w") as file:
        file.write("edited")
    unnamed, root = add("unnamed"), add("root")
    with open(os.fsencode(unnamed) + b"/caf\xe9", "w") as file:
        file.write("new")
    run(env, "git", "init", "-q", "--bare", root)

    for path, reason in (
        (clone, b"another repository: hidden/deep/project"),
        (bare, b"another repository: hidden/store"),
        (module, b"Contains submodules"),
        (bytes_name, b"another repository: hidden/caf"),
        (repo.parent / "skipped", b"name is not UTF-8: caf"),
        (unnamed, b"name is not UTF-8: caf"),
        (root, b"another repository: ."),
    ):
        with terminal(env, BIN, "repos", "--all", "--ascii") as t:
            t.until(path.name.encode())
            # The repository inside has a row of its own and a longer path.
            t.send(b"/feat/" + path.name.encode())
            t.until(b"1 / 1")
            t.send(b"\td")
            t.until(reason)
            t.send(b"yD")
            t.send(b"n")
            t.send(b"q")
            t.finish()
        assert path.exists()
    print("ok  foreign, bare and unused repositories inside a worktree")


@contextlib.contextmanager
def after_removal(env, home, script):
    """Run a script as soon as Git has removed a worktree."""
    folder = home / "wrapper"
    folder.mkdir()
    wrapper = folder / "git"
    wrapper.write_text(
        f'#!{SHELL}\n{shutil.which("git")} "$@" || exit\n'
        f'case " $* " in *" worktree remove "*) {script} >/dev/null 2>&1 ;; esac\n')
    wrapper.chmod(0o700)
    yield dict(env, PATH=f"{folder}:{env['PATH']}")
    shutil.rmtree(folder)


def test_races(env, home, mux):
    """The world can change between the dialog and the deletion."""
    repo = home / "code/beta"
    git = lambda *args: run(env, "git", *args, cwd=repo).strip()
    run(env, "git", "init", "-q", "-b", "main", repo)
    for message in ("one", "two", "three"):
        commit(env, repo, message)
    real = shutil.which("git")

    def add(name):
        path = repo.parent / name
        git("worktree", "add", "-qb", f"feat/{name}", path, "main~2")
        return path

    def delete(env, path, options, *mode, key=b"y Delete"):
        t = Terminal(env, BIN, *mode, "--ascii")
        t.until(path.name.encode())
        delete_row(t, path)
        t.until(key)
        for key in options:
            t.send(key)
            t.until(b"[x] " + key)
        return contextlib.closing(t)

    repos = ("repos", "--all")
    path = add("moving")
    with delete(env, path, [b"b"], *repos) as t:
        git("update-ref", "refs/heads/feat/moving", "main~1")
        t.send(b"y")
        t.until(b"Something changed")
        assert path.exists()
        t.send(b"y")
        t.until(b"deleted, was " + git("rev-parse", "--short=8", "main~1").encode())
        t.send(b"q")
        t.finish()
    assert not git("branch", "--list", "feat/moving")

    path = add("base")
    with delete(env, path, [b"b"], *repos) as t:
        commit(env, repo, "four")
        t.send(b"y")
        t.until(b"Something changed")
        t.send(b"nq")
        t.finish()
    assert path.exists() and git("branch", "--list", "feat/base")

    path = add("notes")
    (path / "drafts").mkdir()
    (path / "drafts/one.md").write_text("one")
    # An ignored file counts as well. The branch still knows an amended commit.
    local = add("local")
    (repo / ".git/info/exclude").write_text("local.env\n")
    (local / "local.env").write_text("one")
    commit(env, local, "draft")
    run(env, "git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-q", "--amend", "--allow-empty", "-m", "final", cwd=local)
    with delete(env, local, [], *repos) as t:
        (local / "local.env").write_text("changed")
        t.send(b"y")
        t.until(b"Something changed")
        t.send(b"nq")
        t.finish()

    # A second lost commit below the same detached one has to be confirmed too.
    lost = repo.parent / "lost"
    git("worktree", "add", "-q", "--detach", lost)
    commit(env, lost, "first")
    with delete(env, lost, [], *repos, key=b"D Delete anyway") as t:
        commit(env, lost, "second")
        run(env, "git", "reset", "-q", "--hard", "HEAD~1", cwd=lost)
        t.send(b"D")
        t.until(b"Something changed")
        t.send(b"nq")
        t.finish()

    for name in ("two.md", "one.md"):
        with delete(env, path, [], *repos, key=b"D Delete anyway") as t:
            (path / "drafts" / name).write_text("more")
            t.send(b"D")
            t.until(b"Something changed")
            t.send(b"nq")
            t.finish()
    assert (path / "drafts/two.md").exists()

    path = add("staged")
    (path / "plan.md").write_text("first")
    run(env, "git", "add", "plan.md", cwd=path)
    (path / "plan.md").write_text("second")
    blob = run(env, "git", "hash-object", "-w", "plan.md", cwd=path).strip()
    with delete(env, path, [], *repos, key=b"D Delete anyway") as t:
        run(env, "git", "update-index", "--cacheinfo", f"100755,{blob},plan.md", cwd=path)
        t.send(b"D")
        t.until(b"Something changed")
        t.send(b"nq")
        t.finish()

    path = add("nicked")
    git("symbolic-ref", "refs/heads/nick", "refs/heads/feat/nicked")
    with delete(env, path, [b"b"], *repos) as t:
        t.send(b"y")
        t.until(b"is in use and was kept")
        t.send(b"q")
        t.finish()
    assert git("rev-parse", "nick")
    git("symbolic-ref", "-d", "refs/heads/nick")

    # A replacement makes an unrelated commit look like a parent of main.
    path = add("graft")
    commit(env, path, "Not merged")
    git("replace", "--graft", "main", "main~1", "feat/graft")
    assert "feat/graft" in git("branch", "--merged", "main")
    with terminal(env, BIN, *repos, "--ascii") as t:
        t.until(b"graft")
        delete_row(t, path)
        assert b"Delete branch" not in plain(t.until(b"y Delete"))
        t.send(b"nq")
        t.finish()
    git("replace", "-d", git("rev-parse", "main"))

    path = add("shared")
    git("worktree", "add", "-q", "--force", repo.parent / "second", "feat/shared")
    with delete(env, path, [b"b"], *repos) as t:
        t.send(b"y")
        t.until(b"is in use and was kept")
        t.send(b"q")
        t.finish()
    assert git("branch", "--list", "feat/shared") and not path.exists()

    for name, ref in (("late-tip", "feat/late-tip"), ("late-base", "main")):
        path = add(name)
        main = git("rev-parse", "main")
        script = f"{real} -C '{repo}' update-ref refs/heads/{ref} main~1"
        with after_removal(env, home, script) as patched, delete(patched, path, [b"b"], *repos) as t:
            t.send(b"y")
            t.until(b"was kept because it or main has changed")
            t.send(b"q")
            t.finish()
        assert git("branch", "--list", f"feat/{name}") and not path.exists()
        git("update-ref", "refs/heads/main", main)

    path = add("alias")
    git("branch", "target", "feat/alias")
    script = f"{real} -C '{repo}' symbolic-ref refs/heads/feat/alias refs/heads/target"
    with after_removal(env, home, script) as patched, delete(patched, path, [b"b"], *repos) as t:
        t.send(b"y")
        t.until(b"Branch feat/alias is in use and was kept")
        t.send(b"q")
        t.finish()
    assert git("symbolic-ref", "refs/heads/feat/alias") == "refs/heads/target"

    # tmux lists the session with other windows first, so the dialog offers it.
    path = add("borrowed")
    inside = mux("new-session", "-d", "-P", "-F", "#{pane_id}", "-s", "many", "-c", path)
    mux("new-window", "-d", "-t", "many:", "-c", home)
    mux("new-session", "-d", "-s", "single", "-c", home)
    mux("link-window", "-d", "-s", "many:0", "-t", "single:7")
    mux("kill-window", "-t", "single:0")
    with delete(env, path, [b"p"], *repos) as t:
        t.send(b"y")
        t.until(b"Closed 0 of 1 pane")
        t.send(b"q")
        t.finish()
    assert mux("list-panes", "-s", "-t", "single", "-F", "#{pane_id}") == inside
    mux("kill-session", "-t", "single")
    mux("kill-session", "-t", "many")

    path = add("group")
    mux("new-session", "-d", "-s", "only", "-c", home)
    inside = mux("new-window", "-d", "-P", "-F", "#{pane_id}", "-t", "only:", "-c", path)
    mux("new-session", "-d", "-t", "only", "-s", "view")
    with delete(env, path, [b"p"], *repos) as t:
        t.send(b"y")
        t.until(b"Closed 1 pane")
        t.send(b"q")
        t.finish()
    assert inside not in mux("list-panes", "-a", "-F", "#{pane_id}").splitlines()
    mux("kill-session", "-t", "view")
    mux("kill-session", "-t", "only")

    path = add("panes")
    other = mux("new-session", "-d", "-P", "-F", "#{pane_id}", "-s", "only", "-c", home)
    inside = mux("split-window", "-d", "-P", "-F", "#{pane_id}", "-t", other, "-c", path)
    script = f"TMUX_TMPDIR='{home}' {shutil.which('tmux')} kill-pane -t {other}"
    with after_removal(env, home, script) as patched, delete(patched, path, [b"p"], *repos) as t:
        t.send(b"y")
        t.until(b"Closed 0 of 1 pane")
        t.send(b"q")
        t.finish()
    assert mux("list-panes", "-s", "-t", "only", "-F", "#{pane_id}") == inside
    mux("kill-session", "-t", "only")

    path = add("busy")
    pane = mux("new-window", "-d", "-P", "-F", "#{pane_id}", "-t", "test:", "-c", path, home / "bin/claude", "--noprofile", "--norc")
    agent = wait_for(lambda: next((a for a in json.loads(run(env, BIN, "list", "--json")) if a["target"]["id"] == pane), None), "No agent")
    session = home / f".claude/sessions/{agent['foreground_pid']}.json"
    state = lambda status: session.write_text(json.dumps(dict(
        pid=agent["foreground_pid"], status=status, statusUpdatedAt=int(time.time() * 1000))))
    state("idle")
    # An idle agent says nothing about the agents that it has started.
    for helper in ("claude", "codex"):
        mux("send-keys", "-t", pane, f"{helper} -c 'sleep 60; :' &", "Enter")
        parent = f"PPid:\t{agent['foreground_pid']}\n"
        children = lambda: [p.parent.name for p in Path("/proc").glob("[0-9]*/status")
                            if (text := read(p)).startswith(f"Name:\t{helper}\n") and parent in text]
        child, = wait_for(children, helper)
        with delete(env, path, [], key=f"{helper} is open here and may still be working".encode()) as t:
            t.send(b"nq")
            t.finish()
        os.kill(int(child), signal.SIGKILL)
    wait_for(lambda: not children(), "The helper is still running")
    with delete(env, path, []) as t:
        state("busy")
        t.send(b"y")
        assert b"claude is open here with status RUNNING" in plain(t.until(b"Something changed"))
        t.send(b"nq")
        t.finish()
    assert path.exists()
    session.unlink()
    mux("kill-pane", "-t", pane)
    print("ok  changes between the dialog and the deletion")


def test_tools(env, home, repo, mux):
    (home / "tool box").mkdir()
    env = dict(env, PATH=f"{home}/tool box:{env['PATH']}")
    for name in ("lazygit", "note editor"):
        tool = home / "tool box" / name
        tool.write_text(f'#!{SHELL}\nprintf "%s|" "$PWD" "$@" > "$HOME/called"\n')
        tool.chmod(0o700)
    called = home / "called"
    plain_env = {k: v for k, v in env.items() if k not in ("VISUAL", "EDITOR")}
    with terminal(plain_env, BIN, "--ascii") as t:
        t.until(b"hello.blood")
        t.send(b"e")
        t.until(b"Set VISUAL or EDITOR")
        t.send(b"q")
        t.finish()
    with terminal(dict(env, VISUAL="missing-editor"), BIN, "--ascii") as t:
        t.until(b"hello.blood")
        t.send(b"e")
        t.until(b"is not installed")
        t.send(b"q")
        t.finish()
    odd = repo / "odd $(touch INJECTED) name;"
    odd.write_text("new\n")
    # Both names look the same on screen. Git ignores the second one.
    twin, other = repo / "twin\tname", repo / "twin name"
    twin.write_text("from the new file\n")
    other.write_text("from the ignored file\n")
    (repo / ".git/info/exclude").write_text("twin name\n")
    with terminal(env, BIN, "--ascii") as t:
        t.until(b"hello.blood")
        t.send(b"\t/twin\r")
        t.until(b"Press Enter to show its contents")
        t.send(b"\r")
        assert b"ignored file" not in plain(t.until(b"from the new file"))
        t.send(b"q")
        t.finish()
    option = "--wait;$(touch${IFS}INJECTED)"
    editor = dict(env, VISUAL=f"'note editor' {option}")
    for keys, arguments in (
        (b"l", []),
        (b"e", [option, str(repo)]),
        (b"\t/hello\re", [option, str(repo / "src/hello.blood")]),
        (b"\t/odd\re", [option, str(odd)]),
        (b"\t/twin\re", [option, str(twin)]),
    ):
        with terminal(editor, BIN, "--ascii") as t:
            t.until(b"hello.blood")
            for key in keys.split(b"\r"):
                t.send(key if key == keys.split(b"\r")[-1] else key + b"\r")
                time.sleep(.1)
            t.finish()
        wait_for(lambda: called.exists() and called.stat().st_size, keys)
        assert called.read_text() == "|".join([str(repo), *arguments]) + "|", called.read_text()
        called.unlink()
    strange = repo.parent / "odd #{pane_id};"
    run(env, "git", "init", "-q", strange)
    with terminal(env, BIN, "repos", "--all", "--ascii", "--root", strange) as t:
        t.until(b"CLEAN")
        t.send(b"/odd\t")
        t.send(b"l")
        t.finish()
    wait_for(lambda: called.exists() and called.stat().st_size, "strange directory")
    assert called.read_text() == f"{strange}|", called.read_text()
    shutil.rmtree(strange)
    assert not list(home.rglob("INJECTED"))
    for path in (odd, twin, other):
        path.unlink()
    print("ok  editor and lazygit from the agent view")


def test_waiting(env, home, mux):
    rows = json.loads(run(env, BIN, "list", "--json"))
    agent = next(a for a in rows if a["target"]["id"] == "%0")
    session = home / f".claude/sessions/{agent['foreground_pid']}.json"
    mux("swap-window", "-d", "-s", "%0", "-t", "%1")
    screen = lambda: run(env, BIN, "--once", "--no-color", "--ascii")
    order = lambda text: text.index("linked tree") < text.index("./src" if "./src" in text else "alpha/src")
    assert order(screen()), screen()
    session.write_text(json.dumps(dict(pid=agent["foreground_pid"], status="waiting", statusUpdatedAt=int(time.time() * 1000))))
    assert not order(screen()), screen()
    session.unlink()
    mux("swap-window", "-d", "-s", "%0", "-t", "%1")
    print("ok  waiting agents first")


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
    mux("send-keys", "-t", "%1", r"printf '\e[2J\e[H'", "Enter")
    for title, running in (("✳ Idle", "RUN:1"), ("⠧ Working", "RUN:2")):
        mux("select-pane", "-t", "%1", "-T", title)
        wait_for(lambda: "IN:0" in run(env, BIN, "status", "--session", "$0"), "The prompt is still visible")
        assert running in run(env, BIN, "status", "--session", "$0"), title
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


def test_inner_terminal(env, home, repo, mux):
    # Like devenv, relay a shell that runs in a terminal of its own.
    relay = "import pty; pty.spawn(['bash', '--noprofile', '--norc'])"
    window = mux("new-window", "-d", "-P", "-F", "#{window_id}", "-t", "test:", "-c", repo,
                 home / "bin/codex", "--noprofile", "--norc")
    first, second = (mux("split-window", "-d", "-P", "-F", "#{pane_id}", "-t", window, "-c", repo,
                         sys.executable, "-c", relay) for _ in range(2))

    def agents():
        rows = json.loads(run(env, BIN, "list", "--json"))
        return {a["target"]["id"]: a for a in rows if a["target"]["window"] == window}

    wait_for(lambda: all("$ " in mux("capture-pane", "-p", "-t", pane) + " " for pane in (first, second)), "No inner prompt")
    assert len(agents()) == 1
    mux("send-keys", "-t", first, "cd src && claude --noprofile --norc", "Enter")
    mux("send-keys", "-t", second, "claude -c 'sleep 30; :' & touch started", "Enter")
    wait_for(lambda: first in agents(), "Agent in the inner terminal not found")
    wait_for((repo / "started").exists, "Background job did not start")
    rows = agents()
    assert len(rows) == 2 and second not in rows, rows
    agent = rows[first]
    assert agent["name"] == "claude" and agent["cwd"] == str(repo / "src"), agent
    session = home / f".claude/sessions/{agent['foreground_pid']}.json"
    session.write_text(json.dumps(dict(pid=agent["foreground_pid"], status="waiting")))
    assert agents()[first]["state"] == "INPUT"
    with terminal(env, "tmux", "attach-session", "-t", "test") as client:
        client.until(b"claude")
        client.send(b"\x02a")
        client.until(b"AGENTS")
        client.send(b"/" + first.encode())
        client.until(b"1 / 1")
        client.send(b"\r")
        wait_for(lambda: mux("display-message", "-p", "-t", "test:", "#{pane_id}") == first, "No jump to the inner agent")
        client.send(b"\x02d")
        client.process.wait(timeout=3)
    mux("send-keys", "-t", first, "exit", "Enter")
    wait_for(lambda: first not in agents(), "Agent is still listed after it ended")
    mux("kill-window", "-t", window)
    print("ok  agents in an inner terminal beside other panes")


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
            test_files(env)
            test_status(env, mux)
            test_refresh(env, home, worktree)
            test_cancel_git(env, home, repo)
            test_bindings(env, mux, repo)
            test_delete_agent(env, worktree)
    with fixture() as data, server(*data) as mux:
        env, home, repo, worktree = data
        test_waiting(env, home, mux)
        test_tools(env, home, repo, mux)
        test_cleanup(env, repo, *test_create(env, home, repo, mux), mux)
        test_last_pane(env, home, worktree, mux)
    with fixture() as data, server(*data) as mux:
        test_inner_terminal(*data[:3], mux)
    with fixture() as data:
        test_branch(data[0], data[2])
        test_large_diff(data[0], data[2])
        test_delete(*data[:3])
        test_nested(data[0], data[2])
    with fixture() as data, server(*data) as mux:
        env, home, _, worktree = data
        test_races(env, home, mux)
        test_focus_identity(env, home, worktree, mux)
