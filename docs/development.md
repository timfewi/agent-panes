# Development

## Build and test

```sh
nix develop
make check
make test-tmux
make test-kitty
make bench
nix flake check
```

For development without Nix use Blood 0.0.30, Clang and GNU Make. The
lockfile has no third-party Blood dependencies. The release executable is
`build/agent-panes`. Use `make install DESTDIR="$PWD/build/stage" PREFIX=/usr`
to inspect a staged install.

- `make check` typechecks, lints, runs the native Blood tests and renders a demo.
- The terminal tests use Python 3.11+, Bash and Git. They create temporary
  checkouts and shells named after agents. They never start a real AI client.
- `make test-tmux` uses a private socket and PTYs to test the bindings, Git
  isolation, the file and branch views, creating and deleting worktrees,
  cancellation, resizing and terminal restoration.
- `make test-kitty` needs Kitty, `kitten`, Xvfb and software OpenGL. The test
  driver controls a separate Kitty instance over a private Unix socket.
  The overlays use the permissions in the shipped configuration.
- `nix flake check` builds the package, checks the native tests and runs the
  tmux suite against the installed binary and bindings. The Kitty suite is
  separate so the default check can run on a headless host.

To test a specific package, set `AGENT_PANES_BIN` to the full executable
path and `AGENT_PANES_BINDINGS` to its directory of configuration snippets.

## Benchmarks

```sh
make bench BENCH_ARGS="--panes 1 10 50 --rounds 20"
```

Each sample starts a fresh process against the same running tmux server.
The timer starts before opening the PTY and stops at the first agent name
and then the first tracked filename in the preview. It measures data at the
PTY, excluding terminal drawing and compositor latency. Filesystem caches
are left warm. The optional `--baseline PATH` accepts a trusted Python
implementation with the same `workspace` command and output markers.

One example run of the Linux x86_64 Nix release build with tmux 3.8, a
small edited checkout and a clean linked worktree gave these times in ms.
Real session logs and large repositories can change the results.

| Panes | First row median | First row p95 | Git median | Git p95 |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 6.54 | 8.36 | 19.10 | 33.84 |
| 10 | 8.25 | 14.77 | 22.61 | 36.81 |
| 50 | 12.36 | 16.30 | 29.46 | 38.35 |

With 50 panes and an artificial two-second Git delay, the p95 time from a
navigation key to changed row text was 1.95 ms in this sample.

## Code map

- [main](../src/main.blood) parses CLI arguments. The
  [tmux](../src/tmux.blood) and [Kitty](../src/kitty.blood) adapters supply a
  common [model](../src/model.blood) to [discovery](../src/discovery.blood).
- [app](../src/app.blood) owns raw mode, polling, refreshes and workers.
  [process](../src/process.blood) limits output, enforces deadlines and
  cancels obsolete queries. [overlay](../src/overlay.blood) keeps keystrokes
  separate from Kitty replies in the interactive overlay.
- [navigation](../src/navigation.blood) updates selection and filters.
  [table](../src/table.blood), [screen](../src/screen.blood) and
  [preview](../src/preview.blood) render in terminal cells.
- [files](../src/files.blood) moves the focus between the list, the changed
  files and a diff. [diff](../src/diff.blood) parses patches into display rows.
  [branch](../src/branch.blood) finds the main branch and reads the commits
  that are not on it.
- [create](../src/create.blood) adds a worktree and [worktree](../src/worktree.blood)
  inspects and deletes one. Both share a worker that is never cancelled, so
  closing the picker waits for them. [dialog](../src/dialog.blood) draws their
  dialogs. [launch](../src/launch.blood) opens shells, editors, `lazygit` and
  agents in new windows.
- [git](../src/git.blood) and [repositories](../src/repositories.blood)
  share Git command preparation. [activity](../src/activity.blood) reads
  bounded local metadata. [controller](../src/controller.blood) handles
  opt-in registrations.

[BUILD.sangulum](../BUILD.sangulum) describes the optional Sangulum target.
With Sangulum Build installed, inspect it with
`sangulum plan agent-panes --project . --json`. Keep its file lists current
when adding or removing modules. The regular build uses the native Blood
compiler. Neither Sangulum nor a JIT is needed at runtime.
