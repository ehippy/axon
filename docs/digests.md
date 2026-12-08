# Digests

A few bullets on what each project received in the last 24 hours, and on what each agent did
on each host. They are there for other surfaces to read: a mirror, a handset, a morning brief.

Off by default. Give the server an OpenAI-compatible endpoint:

```sh
axon-server ... --summary-url http://gateway.example:4000/v1 --summary-model small-fast-model
```

`--summary-key-file` names a file with a key, if the endpoint wants one. The environment
variables `AXON_SUMMARY_URL`, `AXON_SUMMARY_MODEL` and `AXON_SUMMARY_KEY_FILE` do the same.

## Reading them

`GET /digests`, or the retained MQTT topic `axon/activity/digest`, which carries the same JSON:

```json
{"version": 1, "enabled": true, "period_seconds": 86400,
 "projects": [{"id": "<project id>", "name": "axon", "headline": "Parser rewritten, release waiting",
               "bullets": ["Replaced the parser and its tests", "Needs you: pick a release date"],
               "sessions": 4, "live": 1, "last_activity": 1790000000.0, "written_at": 1790000100.0}],
 "agents": [{"machine": "forge", "agent": "claude", "headline": "...", "bullets": ["..."],
             "sessions": 2, "live": 1, "last_activity": 1790000000.0, "written_at": 1790000100.0}]}
```

Most recently active first. `live` counts sessions working, waiting or blocked now. There are
1 to 5 bullets; one that starts with `Needs you:` asks for a decision. `headline` can be empty.
Names, counts and hidden projects are current on every read; the words are as of `written_at`.
Like the other read routes, `/digests` needs no token, so anyone who can reach the server or
the broker can read it.

## How they are written

The material is what the journal already holds: session titles, status lines, outcomes and
blockers. Conversation text is not read, even where a host shares it. Status lines come from the
watcher's [summaries](../watcher/README.md#summaries), so turn those on too; without them a digest
has only titles to go by. Sessions outside a git repository appear under their agent only, and
hidden projects nowhere.

A digest is rewritten when its material changed, at most every ten minutes. If the endpoint
fails, the last digest stays and the server tries again a minute later. A project or agent with
nothing new for 24 hours drops out. A model writes these, so treat them as a pointer to the
sessions, not as a record.
