# axon-watch

Reports agent sessions to Axon by reading the transcripts agents already write,
from outside the agent. Nothing is installed into any agent: no hooks, no skill,
no settings entries, no reporting instructions in context. An agent session runs
exactly as it would on a host without Axon.

It publishes through the same reporter, outbox, host identity and session hashing
the plugin hooks used, so the server, dashboard and handset need no change and a
host's sessions keep their source label when it switches over.

| Agent | Reads | Reports |
| --- | --- | --- |
| Claude Code | `~/.claude/projects/*/*.jsonl` (`CLAUDE_CONFIG_DIR`) | turn start, tool activity, end of turn, interrupt, tokens, the session's generated title as its goal, exit |
| Codex | `~/.codex/sessions/**/rollout-*.jsonl` (`CODEX_HOME`) | turn start, tool activity, end of turn, interrupt, tokens, exit |

Hermes, Pi and OpenCode are not covered yet.

## What it reads

Line types, session ids, the working folder, timestamps, tool **names**, a turn's
stop reason, token counts, and Claude Code's own generated session title. A user
message's text is looked at only to tell a typed prompt from an interrupt notice or
a harness wrapper; it is not kept or sent. Replies, thinking, tool arguments and
tool output are skipped. Project and branch come from the folder's git checkout, as
with hooks. Set `AXON_WATCH_TITLES=0` to keep titles on the host. The opt-in
dashboard chat (`AXON_TRANSCRIPT=claude`) works as before.

## Compared with the plugins

Same: session rows, working/waiting state, activity labels (editing, running tools,
researching), tokens, project, branch, the dashboard chat.

Different:

- **Goal** is Claude Code's generated session title rather than one the agent
  wrote. Codex has none, so Codex sessions show no goal. Nothing reports
  `finished` with an outcome or evidence; a finished turn shows as `waiting`.
- **Approvals.** Transcripts do not record a pending permission prompt, so a session
  waiting on one keeps showing `working` until it continues.
- **Ended sessions** show as `stopped` once the agent no longer lists them (`claude
  agents --json`, or the Codex thread's writer lock). A session is only closed after
  it was once seen open, so a listing that does not cover it never closes it by
  mistake; such sessions expire as `lost_contact` instead.
- **No control plane.** No inbox, wake, resume or runner. Dashboard messages to a
  session are not delivered.
- **Delay.** Transcripts are polled every 2 s, and a line is reported once complete.

Lines older than the default lease (15 minutes) are never reported, so the first
start, a restart after downtime, or a resumed old session cannot replay history.
A transcript first seen while quiet is read from its end.

## Switching a host over

Needs the server and broker running, a clone at `~/.local/share/axon/src` (any
checkout works; the service runs `watcher/axon-watch` from it), Python 3.11+ and
`mosquitto_pub`.

```sh
SRC="$HOME/.local/share/axon/src"
git -C "$SRC" pull --ff-only || git clone -q https://github.com/ehippy/axon "$SRC"

# 1. Remove the plugin hooks and the sync timer that would put them back.
#    No --purge: keeps ~/.config/axon/env (the broker) and this host's identity.
python3 "$SRC/plugins/tools/manage.py" uninstall              # plan
python3 "$SRC/plugins/tools/manage.py" uninstall all --apply

# 2. The watcher reads the same settings file the hooks did.
cat ~/.config/axon/env     # needs AXON_BROKER=<broker host>; AXON_MACHINE=auto names the host

# 3. Install and start the user service (systemd on Linux, launchd on macOS).
python3 "$SRC/watcher/axon-watch" install            # plan
python3 "$SRC/watcher/axon-watch" install --apply
```

Then restart agent sessions that were open before step 1; they still carry the
old reporting instructions. If a dotfiles script installs Axon hooks (chezmoi
`run_after_50-axon-agent-hooks.sh`), remove it too, or the hooks come back and
sessions are reported twice. The watcher logs a warning while plugin hooks remain.

On a host already purged with `uninstall --purge`, recreate `~/.config/axon/env`
with `AXON_BROKER=<broker host>` and `AXON_MACHINE=auto` before step 3.

## Running it

```sh
python3 watcher/axon-watch run        # follow transcripts (what the service runs)
python3 watcher/axon-watch once       # one pass, then exit
python3 watcher/axon-watch status     # sessions seen recently, and any plugin hooks left
python3 watcher/axon-watch uninstall --apply
```

`AXON_WATCH_AGENTS` (default `claude,codex`) chooses agents. The log is the user
journal on Linux (`journalctl --user -u axon-watch`) and
`~/.local/state/axon/watch.log` on macOS. Read positions are kept in
`~/.local/state/axon/watcher.sqlite3`.

To update: `git -C "$SRC" pull --ff-only`, then restart the service
(`systemctl --user restart axon-watch` or `launchctl kickstart -k gui/$(id -u)/org.axon.watch`).
