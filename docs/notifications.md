# Notifications

The server can tell you about a question nobody has answered yet. Off by default.

| Target | Option | What happens |
| --- | --- | --- |
| A Glass mirror | `--notify mirror=http://mirror.example:8000` | A note with a soft chime (`notice`). It is taken down once the question is answered. |
| A phone, through [ntfy](https://ntfy.sh) | `--notify ntfy=https://ntfy.example/my-topic` | A push message. It links to the session if `--notify-page` gives this page's address as the phone reaches it. ntfy messages are not taken back. |

A question counts after it has waited `--notify-after` seconds (default 120), so one you answer at
the keyboard stays quiet. Each is sent once, also across restarts. Questions from archived sessions
and hidden projects are not sent. A target that cannot be reached is tried again every minute.

A target that wants a token gets it from a file: `--notify-token-file mirror=/path/to/token`. A mirror token
needs only the `notify` scope: `glassd token add axon notify` on the mirror.

The same settings as environment variables, for a service drop-in (several values are separated by spaces):

```ini
[Service]
Environment=AXON_NOTIFY=mirror=http://mirror.example:8000
Environment=AXON_NOTIFY_TOKEN_FILE=mirror=%h/.config/axon/mirror-token
```

**What is sent:** the agent, the project, the question's status line, the session's title and the
machine's name. A public ntfy server can read that, and so can anyone who guesses the topic, so use your own server
or a private topic.

The questions come from the watcher's [summaries](../watcher/README.md#summaries); without them only
sessions that report themselves blocked or waiting for an approval are sent. The handset needs no
setting: it shows the question and flashes amber.
