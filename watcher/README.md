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
| Codex | `~/.codex/sessions/**/rollout-*.jsonl` (`CODEX_HOME`) | turn start, tool activity, end of turn, interrupt, tokens, the thread's name as its goal, exit |
| Pi | `~/.pi/agent/sessions/*/*.jsonl` (`PI_CODING_AGENT_DIR`) | turn start, tool activity, end of turn, interrupt, tokens, a name set with `/name` as its goal |
| Hermes | `~/.hermes/state.db`, also per profile (`HERMES_HOME`) | turn start, tool activity, end of turn, interrupt, tokens, title as its goal, exit |
| OpenCode | `~/.local/share/opencode/opencode.db` (`XDG_DATA_HOME`) | turn start, tool activity, end of turn, tokens, title as its goal |

Hermes cron jobs and the subagents of Codex, Hermes and OpenCode are left out: they are not
sessions anyone is waiting on, and cron alone would bury the board.

## What it reads

Line types, session ids, the working folder, timestamps, tool **names**, a turn's
stop reason, token counts, and Claude Code's own generated session title. Two titles
live outside the transcript: Codex thread names (`~/.codex/session_index.jsonl`) and the
Claude desktop app's session titles (`claude-code-sessions/` in its data folder, where
only the session id and title are used). A session with no title goes by the opening words
of its first prompt: one line, at most 80 characters. Anything that looks like a secret is
masked in every title first; that is a best effort. No other prompt text is kept or sent, unless you turn on [summaries](#summaries). Replies, thinking,
tool arguments and tool output are skipped. The Hermes and OpenCode databases are opened read-only, and only
when they changed; the queries select the same kind of fields. Project and branch come from the folder's git checkout, as
with hooks. A session outside a checkout shows its folder's name, or for a Hermes
chat where it came from. Set `AXON_WATCH_TITLES=app` to send only titles the apps made, never
prompt words, or `0` to keep all titles on the host. The opt-in
dashboard chat (`AXON_TRANSCRIPT=claude`) works as before.

## Summaries

Off by default. Point the watcher at an OpenAI-compatible endpoint and it keeps one line on
what each live session is doing or waiting for, marks the ones that asked you something, and
titles the sessions their app left untitled. In `~/.config/axon/env`:

```sh
AXON_SUMMARY_URL=http://gateway.example:4000/v1   # /chat/completions is added
AXON_SUMMARY_MODEL=small-fast-model
AXON_SUMMARY_KEY_FILE=~/.config/axon/summary-key  # only if the endpoint wants a key; mode 0600
```

Restart the service after changing them. A session is summarized when its turn ends, and
during a long turn after 20 seconds and then every 2 minutes, if anything happened.

**What leaves the host.** The endpoint gets up to about 6,000 characters of the session's
newest prompts and replies, with the names of the tools used. Never thinking, tool arguments or
tool output. Anything that looks like a secret is masked first; that is a best effort, so use an
endpoint you would trust with the conversation. Axon gets only the line and the title, masked
again. Titles the app made are kept, and `AXON_WATCH_TITLES=app` or `0` also turns off made ones.

A slow or failing model never delays a report: requests run one at a time in the background, a
failure is logged once, and the next try comes a minute later.

## Compared with the plugins

Same: session rows, working/waiting state, activity labels (editing, running tools,
researching), tokens, project, branch, the dashboard chat.

Different:

- **Goal** is the title the app gave the session (the one set in the Claude desktop
  app, else Claude Code's generated title, or Codex's thread name), or the opening of its first
  prompt, rather than one the agent wrote. Nothing reports
  `finished` with an outcome or evidence; a finished turn shows as `waiting`.
- **Approvals.** Transcripts do not record a pending permission prompt, so a session
  waiting on one keeps showing `working` until it continues.
- **Ended sessions** show as `stopped` once the agent no longer lists them (`claude
  agents --json`, or the Codex thread's writer lock). A session is only closed after
  it was once seen open, so a listing that does not cover it never closes it by
  mistake; such sessions expire as `lost_contact` instead. Codex's background server
  holds that lock for about 30 minutes after its CLI quits, so Codex closes late. Hermes records when a session
  ended. Pi and OpenCode do not, so theirs always expire, 15 minutes after the last report.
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

`AXON_WATCH_AGENTS` (default `claude,codex,hermes,opencode,pi`) chooses agents. The log is the user
journal on Linux (`journalctl --user -u axon-watch`) and
`~/.local/state/axon/watch.log` on macOS. Read positions are kept in
`~/.local/state/axon/watcher.sqlite3`.

With `AXON_WATCH_UPDATE=1` in `~/.config/axon/env` the watcher keeps itself up to date. Every
10 minutes it asks the server which commit it has deployed (`GET /update`, so the server needs its
[automatic updates](../docs/install-server.md#automatic-updates)), which means one that passed CI.
It takes that commit from its own clone's `origin`, only if it is on `main` and ahead of the running
one. The new version first has to get through one pass without reporting anything; if it cannot,
the clone goes back and the old version keeps running. A clone with local changes is left alone.

To update by hand: `git -C "$SRC" pull --ff-only`, then restart the service
(`systemctl --user restart axon-watch` or `launchctl kickstart -k gui/$(id -u)/org.axon.watch`).
