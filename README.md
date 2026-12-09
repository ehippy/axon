# Axon

**See what your coding agents are doing, on every machine, and which one is waiting for you.**

![The Today page: one question from Claude at the top, three agents working, and what each project received in the last 24 hours](assets/today.png)

Axon follows Claude Code, Codex, Hermes, OpenCode and Pi from the outside. A small watcher on
each machine reads the session files the agents already write. Nothing is installed into an
agent: no hooks, no skills, no extra instructions in its context.

- **What needs you.** A session that asked you something goes to the top, in its own words.
  It leaves once you answer. The same question can go to a [mirror or a phone](docs/notifications.md).
- **What is running.** One line per session on what it is doing now, kept current while it works.
- **What got done.** A few bullets per project on what it received in the last day, and a line
  on what each agent did on each machine.
- **Answer from the page.** A reply can [resume the session](watcher/README.md#replies) on its own machine,
  once you allow it there.

![A question appears at the top of the page, and goes away once it is answered](assets/question.gif)

The status lines, questions and bullets are written by a model you choose, at any OpenAI-compatible
endpoint, a local one included. Without one, Axon still shows sessions, titles, states and token use.

<table><tr>
<td width="72%"><img src="assets/board.png" alt="The board: sessions grouped by machine, then by agent"></td>
<td width="28%"><img src="assets/today-phone.jpg" alt="The Today page on a phone"></td>
</tr></table>

The pictures show invented sessions. To see the page without any agents:

```sh
python3 tools/demo.py      # then open http://127.0.0.1:8599/
```

## Set it up

1. **One machine runs the server** and an MQTT broker: [install the server](docs/install-server.md).
2. **Each machine with agents runs the watcher**: [install the watcher](watcher/README.md#installing).
   It can keep itself on the version the server runs.
3. **Optional:** [status lines and questions](watcher/README.md#summaries), [digests](docs/digests.md),
   [notifications](docs/notifications.md), [replies](watcher/README.md#replies), and a
   [handset](docs/install-handset.md): a small Raspberry Pi display with buttons and a light.

Axon is made for a private network. The pages it serves can be read by anyone who can reach them, and MQTT is
not encrypted; sending anything to an agent needs a token. See [architecture](docs/architecture.md).

## What is where

| Directory | What it is |
| --- | --- |
| `watcher/` | Follows agents on each machine, writes status lines, delivers replies |
| `server/` | Keeps the history, serves the page and the JSON API, writes digests, sends notifications |
| `handset/native/` | The display, in Rust |
| `runner/` | Resumes sessions for replies; can also start new ones from the page |
| `packages/python/` | Shared event validation and reporting |
| `protocol/` | [Wire contracts](protocol/README.md) and fixtures |
| `clients/query/` | Read-only command line client |
| `integrations/` | [Gabbie voice, Glass status, Claude quota](integrations/README.md) |
| `hardware/` | Parts and enclosure planning |
| `tools/` | Checks, the demo, and the release builder |

[Development and release checks](docs/development.md) · [0.3 migration](docs/migration.md) ·
[hardware specification](docs/SPEC.md) · [prototype notes](docs/PROTOTYPE-PWNAGOTCHI.md)

The enclosure concept is inspired by [Pamir AI's Lapis One](https://www.pamir.ai/).
