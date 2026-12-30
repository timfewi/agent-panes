# Add a custom tmux worker

The workspace can combine local panes with a small JSON file produced by
your own controller. This is optional. No service is installed.

Pass `--controller /absolute/path/to/agents.json` or set
`AGENT_PANES_CONTROLLER`. Use a regular UTF-8 file owned by the current
user with no group or world write permission, preferably mode `0600`.
The size limit is 256 KiB. Replace the file atomically as its contents
change.

## Example

```json
{
  "updated_at": 1767225600,
  "agents": [
    {
      "id": "worker-1",
      "agent": "builder",
      "project": "demo",
      "team": "tools",
      "role": "review",
      "task": "Check the latest changes",
      "state": "RUNNING",
      "updated_at": 1767225596,
      "questions": 0,
      "pane_id": "%12",
      "pane_pid": 12345
    }
  ]
}
```

Use the current Unix time in seconds for the top-level `updated_at`.
The example is intentionally stale. The picker ignores snapshots more
than 30 seconds old, timestamps in the future and snapshots with
`"offline": true`. Local discovery continues in all three cases.

Use `tmux display-message -p '#{pane_id} #{pane_pid}'` in the target pane
to see the two values that must match. `pane_pid` identifies the pane's
initial process. A worker without a live match stays visible but cannot
receive focus. Each worker needs a unique `id`. Only the first live
registration for a given pane can claim it.

States are `IDLE`, `RUNNING`, `INPUT`, `ERROR`, `DONE`, `STOPPED` and
`BLOCKED`. A positive `questions` count takes precedence and yields
`INPUT`. Use short, non-sensitive labels. Paths in label fields are
discarded, and controller rows show the supplied project instead of a
local working directory or a Git patch.
