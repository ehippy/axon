# Claude quota

Feeds the dashboard's Claude meter with the five-hour and seven-day limits. It is a Claude Code
plugin with one function hook that runs after a turn and passes on those two percentages and their
reset times. It reads no conversation, adds nothing to the context and reports no sessions.

Add the folder to `CLAUDE_CODE_PLUGIN_DIRS` in the `env` section of `~/.claude/settings.json`, with
the path of your clone, and reload Claude:

```json
{"env": {"CLAUDE_CODE_PLUGIN_DIRS": "/path/to/axon/integrations/claude-usage"}}
```

It uses the broker in `~/.config/axon/env`. One machine per account is enough.
