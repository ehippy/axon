# axon-watch

Reports agent sessions to Axon by reading the transcripts agents already write,
from outside the agent. Nothing is installed into any agent: no hooks, no skill,
no settings entries, no reporting instructions in context. An agent session runs
exactly as it would on a host without Axon.

It publishes through the shared reporter, with its outbox, host identity and session hashing.

| Agent | Reads | Reports |
| --- | --- | --- |
| Claude Code | `~/.claude/projects/*/*.jsonl` (`CLAUDE_CONFIG_DIR`) | turn start, tool activity, end of turn, interrupt, tokens, the session's generated title as its goal, exit |
| Codex | `~/.codex/sessions/**/rollout-*.jsonl` (`CODEX_HOME`) | turn start, tool activity, end of turn, interrupt, tokens, the thread's name as its goal, exit |
| Pi | `~/.pi/agent/sessions/*/*.jsonl` (`PI_CODING_AGENT_DIR`) | turn start, tool activity, end of turn, interrupt, tokens, a name set with `/name` as its goal |
| Hermes | `~/.hermes/state.db`, also per profile (`HERMES_HOME`) | turn start, tool activity, end of turn, interrupt, tokens, title as its goal, exit, shared files |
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

## Git changes

On by default. At the end of each turn, a session's card shows what it changed in its git checkout since
the watcher first saw it: lines added and removed, files, commits and the main languages, as in
`+412 −87 · 9 files · 2 commits · Python, JavaScript`. Its details list every language.

- **Commits** are the ones made in that checkout, read from its own record of HEAD (the reflog). Pulled
  or merged work is left out, and a session's commits still count after its branch is merged and deleted.
- **Uncommitted** work counts too: staged, unstaged and new files.
- Lockfiles, vendored folders, minified files and anything `.gitattributes` marks `linguist-generated`
  or `linguist-vendored` are left out of the lines.
- Two sessions in one checkout share its changes, so both are marked **shared folder**. Give each agent
  its own worktree to tell their work apart. Your own edits in that checkout count as well.
- Git runs without optional locks, so counting never makes an agent's own commit fail.

**What leaves the host.** Numbers and language names only: never a path, file name or commit.
`AXON_WATCH_CHANGES=0` turns it off.

## Media

Off by default. With media on, the dashboard shows what sessions show you: files Claude Code hands
you with `SendUserFile` and Hermes sends with a `MEDIA:` line, pictures you send Hermes, and the newest
picture a Claude Code session looked at (browser, simulator and desktop screenshots, images it read).
In `~/.config/axon/env`:

```sh
AXON_MEDIA=shared,screenshots       # or all, or just one of them
```

It uses the host's credential, like replies: run `axon-watch enroll` if the host has none, then
restart the service and look for `ferrying` in the log.

- **Shared files** are read from disk as soon as their line appears, before a scratchpad is
  cleared. Only pictures (PNG, JPEG, GIF, WebP, SVG), PDFs and videos (MP4, WebM, MOV) up to 8 MB
  go; anything else an agent shares stays on the host. The caption goes along, masked like titles.
- **Screenshots** come out of the transcript itself. A turn can take dozens, so the first goes at
  once, then at most one a minute per session, and the last one when the turn ends.
- Like everything else the watcher reports, nothing older than 15 minutes is sent, so turning it
  on does not upload history.

**What leaves the host.** Pixels cannot be masked the way text is: whatever was on screen, a
password field or a private message included, goes to the server as it was. Turn on `shared`
alone if that matters on this host. The server keeps media for a week by default and checks each
file's type from its bytes.

## Replies

Off by default. With replies on, a message written in a session's details on the dashboard continues
that session on its own machine. In `~/.config/axon/env`:

```sh
AXON_WATCH_REPLY=claude,codex,pi     # or all
```

Then give the host its credential, reinstall the service and look for `delivering replies to` in the log:

```sh
python3 "$SRC/watcher/axon-watch" enroll            # over SSH to the broker host, or with AXON_INPUT_TOKEN_FILE
python3 "$SRC/watcher/axon-watch" install --apply
```

The watcher asks the server for replies; nothing on the host listens. A reply is delivered only if
the sender has the server's input token, you allowed wake for that session, and nothing has the
session open, because resuming an open one would split it in two:

| Agent | When a reply can be delivered |
| --- | --- |
| Claude Code | the session is not listed by `claude agents`: closed in the app and the terminal |
| Codex | always; an open thread gets it through Codex's own queue |
| Pi | no Pi runs in the session's folder |
| OpenCode | no OpenCode window is open on the host; its background server may run |
| Hermes | Hermes has marked the session ended |

For a session you still have open, the page says to reply there. A reply that could not be delivered within an hour is
dropped from delivery, since the question was probably answered at the keyboard by then.

The resumed turn runs unattended with the agent's own rules. Claude gets `--permission-mode dontAsk` and Codex
the `workspace-write` sandbox, unless `[resume]` in `~/.config/axon/runner.toml`
[says otherwise](../runner/README.md#resuming-ended-sessions-18). No flag that skips permission checks is ever passed. **Pi
has no permission checks of its own**, so a reply to Pi can run anything you can. Output stays in
`~/.local/state/axon/runner/` on the host.

## Good to know

- **Titles** start as the one the app gave the session, or the opening of its first prompt. With
  [summaries](#summaries) on, the model retitles a session at the end of a turn once the conversation has
  moved on, so a chat that opened with a greeting ends up named for what it became. A name you chose stays:
  Pi's `/name`, or a session you renamed in its app. A finished
  turn shows as `waiting`; nothing reports an outcome or evidence.
- **Approvals.** Transcripts do not record a pending permission prompt, so a session
  waiting on one keeps showing `working` until it continues.
- **Ended sessions** show as `stopped` once the agent no longer lists them (`claude
  agents --json`, or the Codex thread's writer lock). A session is only closed after
  it was once seen open, so a listing that does not cover it never closes it by
  mistake; such sessions expire as `lost_contact` instead. Codex's background server
  holds that lock for about 30 minutes after its CLI quits, so Codex closes late. Hermes records when a session
  ended. Pi and OpenCode do not, so theirs always expire, 15 minutes after the last report.
- **Delay.** Transcripts are polled every 2 s, and a line is reported once complete.

Lines older than the default lease (15 minutes) are never reported, so the first
start, a restart after downtime, or a resumed old session cannot replay history.
A transcript first seen while quiet is read from its end.

## Installing

Needs the server and broker running, Python 3.11+, git and `mosquitto_pub`.

```sh
SRC="$HOME/.local/share/axon/src"
git clone -q https://github.com/ehippy/axon "$SRC"      # any checkout works; the service runs from it

mkdir -p ~/.config/axon
cat >> ~/.config/axon/env <<'EOF'
AXON_BROKER=broker.example
AXON_MACHINE=auto
AXON_WATCH_UPDATE=1
EOF

python3 "$SRC/watcher/axon-watch" install            # shows the plan
python3 "$SRC/watcher/axon-watch" install --apply    # systemd on Linux, launchd on macOS
```

`AXON_MACHINE=auto` shows the machine under its host name. `AXON_WATCH_UPDATE=1` keeps it up to date, see below.

### Removing the old plugins

Axon used to install hooks into each agent. They are gone from the repository, but a host that
still has them reports every session twice, and the watcher logs a warning. The last version with
the uninstaller is commit `1d23505`:

```sh
git clone -q https://github.com/ehippy/axon /tmp/axon-old && git -C /tmp/axon-old checkout -q 1d23505
python3 /tmp/axon-old/plugins/tools/manage.py uninstall              # plan
python3 /tmp/axon-old/plugins/tools/manage.py uninstall all --apply
```

Do not add `--purge`: it would remove `~/.config/axon/env` and the host's identity. Restart agent sessions that were open before.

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
