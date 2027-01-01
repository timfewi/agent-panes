# agent-panes

Find the terminal where an agent is working. See its repository, current
directory, branch and linked worktree, inspect the changes, then press
**Enter** to go there.

![Agent list with the selected directory and working tree in a terminal](docs/preview.png)

This native Linux app is written in [Blood](https://github.com/anomalyco/blood). It runs
as a **tmux popup** or a **Kitty overlay**. The picker uses your terminal
colors and works without a daemon, Python or an AI account.

## Try it without changing your config

With Nix and flakes enabled, run the interactive demo from any terminal.

```sh
nix run github:timfewi/agent-panes -- --demo
```

Use `j` or `k` to move, `p` to view a patch and `q` to quit. The demo and
the screenshot use synthetic data. To try real agent panes inside tmux,
swap `--demo` for `workspace --backend tmux`.

## Install

You need Git and either tmux or Kitty with its `kitten` CLI. Tests cover
Linux x86_64 with tmux 3.8 and Kitty 0.51.1. A Nerd Font provides the icons.
Use `--ascii` or set `AGENT_PANES_ASCII=1` for plain markers. Set `NO_COLOR=1`
to disable colors.

**From source** with Blood 0.0.30, Clang and GNU Make installed

```sh
git clone https://github.com/timfewi/agent-panes.git
cd agent-panes
make
./build/agent-panes --demo
make install
```

The default install prefix is `~/.local`. Put `~/.local/bin` on the PATH
inherited by your terminal. For a different prefix use
`make install PREFIX=/usr/local` and adjust the includes below.

**With Nix** use `nix profile add github:timfewi/agent-panes`. Replace
`~/.local` below with your profile path, typically `~/.nix-profile`.
The Nix package puts the absolute executable path in each binding.
[Home Manager](#home-manager) can install the package and configure both
terminals in one step.

**Choose your project directory.** Git previews and repository discovery
default to `~/code`. Set `AGENT_PANES_ROOT` in the environment of the tmux
server or Kitty process, or append `--root /absolute/path` to a binding.
Agent rows still show their location outside this directory.

## Connect a terminal

Include only the bindings you want, or copy individual lines from
[integrations](integrations/) and change the keys. These mappings replace
existing actions on the same keys.

| Action | tmux | Kitty |
| --- | --- | --- |
| Agent workspace | Prefix then `a` | Ctrl+Shift+A |
| Next agent | Prefix then `A` | Ctrl+Shift+Alt+A |
| All panes with a live preview (extra) | Prefix then `w` | Ctrl+Shift+Alt+P |
| Repository picker (extra) | Prefix then `e` | Ctrl+Shift+Alt+E |

### tmux

Add the following to `~/.tmux.conf` or your XDG tmux config and reload it.
The optional `w` mapping replaces the built-in window picker.

```tmux
source-file ~/.local/share/agent-panes/tmux.conf
# source-file ~/.local/share/agent-panes/tmux-extras.conf
```

The workspace lists agents across sessions and deduplicates linked panes.
The bindings pass the original client, session and pane IDs to the popup.
A jump rechecks the target and preserves zoom. The all-pane view uses the
originating session.

### Kitty

Add the following to `kitty.conf` and reload the config.

```conf
include ~/.local/share/agent-panes/kitty.conf
# include ~/.local/share/agent-panes/kitty-extras.conf
```

The bindings give the launched overlay permission to run `ls` and
`focus-window`. The live view also gets `get-text`. The repository picker
gets `ls` and `launch`. Global remote control can stay off. A command typed
directly into a normal Kitty shell needs its own remote control access.
Kitty lists windows in its own instance. Inside tmux, use the tmux binding
to reach individual panes.

### Home Manager

Add `inputs.agent-panes.url = "github:timfewi/agent-panes";` to your flake.
Pass `inputs` to your home configuration through `extraSpecialArgs`, then
choose the terminals you already use.

```nix
{ inputs, config, ... }:
{
  imports = [ inputs.agent-panes.homeModules.default ];

  programs.agent-panes = {
    enable = true;
    tmux = true;
    kitty = true;
    extras = false;
    root = "${config.home.homeDirectory}/code";
  };
}
```

The module installs the program and adds includes to the selected Home
Manager terminal modules. Enable `programs.tmux` or `programs.kitty`
separately. A new session picks up changes to the root variable.

## Controls

| Key | Action |
| --- | --- |
| `j` / `k` or arrows, `g` / `G` | Move, go to first or last |
| `/` or `i` | Search agent, state, path, branch, workspace or pane ID |
| Enter | Jump to the selection, or open a shell in the selected repo |
| `p` | Switch between files and patch, or hide the live screen |
| `d` | Show paths relative to the repo and extra details |
| `[` / `]`, Page Up / Page Down | Scroll by line or half a page |
| Tab, Ctrl+W | Filter for input requests or the current window |
| Ctrl+U / Ctrl+D, End | Scroll a live screen, then resume following it |
| `l` in repos | Open `lazygit` in a new window or tab if installed |
| Ctrl+R | Clear filters and refresh |
| Esc, `q`, Ctrl+C | Cancel search with Esc or close the picker |

The directory and repository columns have priority on narrow screens.
A path such as `./src` is relative to the displayed checkout. A leading
ellipsis means earlier folders were omitted. The selected directory appears
again above the preview. At heights below 16 rows the list takes the full view.

## Commands and data

```sh
agent-panes workspace --backend tmux
agent-panes list --json
agent-panes repos --root "$HOME/projects" --all --json
agent-panes --demo --once --no-color --ascii --width 100 --height 25
agent-panes --help
```

- `workspace` is the default. `list` prints tab-separated ID, state, agent,
  repo, directory, worktree, branch, workspace and pane index. `--json`
  exposes the structured rows. `next` skips detached controller records.
- The default agent names are `codex`, `claude`, `gemini`, `opencode`,
  `jcode`, `co`, `oc` and `aider`. Add executable names with
  `--agents worker,helper` or `AGENT_PANES_AGENTS`. Discovery uses the local
  foreground process. An SSH client or nested multiplexer can hide it.
- Activity is best effort. The workspace consults local process metadata,
  Claude session status and event headers from the last 256 KiB of a
  uniquely identified open Codex rollout. Event text is never rendered.
  Missing or ambiguous evidence can leave the state `UNKNOWN`. The age
  refers to the last observed update. Use `--no-activity` or set
  `AGENT_PANES_ACTIVITY=0` to skip all Claude and Codex session files.
- The workspace refreshes status every second and Git every three seconds.
  Git previews run in the background. Net line counts compare tracked
  files against HEAD for up to 200 changed entries. The patch separates
  edited and staged changes. Untracked files appear by name only.
- `open` shows terminal contents, which can include private material.
  On tmux, `open` and `status` also use visible screen cues for activity.
  `status` can record a seen marker in the pane option `@agent_seen`.
  The normal workspace does not capture terminal screens.
- `repos` pins the current checkout and streams changed repositories.
  Use `--all` to include clean ones. It scans at most six levels below
  the root, skips symlinked directories and common build caches, and
  uses up to four Git workers. Refresh with Ctrl+R.
- Optionally supply a [controller summary](docs/controller.md) with
  `--controller FILE` or `AGENT_PANES_CONTROLLER` to add custom workers to
  the tmux workspace.

## Privacy

The app works locally. It uses tmux or Kitty, reads foreground process
metadata and invokes Git for the selected checkout. It sends no telemetry
and keeps no activity database. Kitty's window listing can contain command
arguments and environment variables. The picker discards these after
extracting the program name and location.

Use a project root containing trusted local checkouts. Patches show
tracked edits after terminal control characters are removed. Live screens,
paths, branch names and JSON exports can contain private information.
**Use `--demo` for screenshots and bug reports.** The workspace never stages,
commits or changes files in the selected repo.

## Contributing

See the [development guide](docs/development.md) to build the program,
run the terminal tests and reproduce the benchmarks. Please include the
terminal version, the keys you pressed and a minimal example when reporting
a problem.

[MIT license](LICENSE) © 2026 timfewi
