from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
for package in ('watcher', 'packages/python/axon_reporter', 'packages/python/axon_protocol'):
    sys.path.insert(0, str(ROOT / package))
from axon_watcher import watch

CLAUDE_ID = '11111111-2222-3333-4444-555555555555'
CODEX_ID = '019a0000-1111-7222-8333-944444444444'
SECRET = 'sk-ant-THISISAPROMPTSECRET1234567890'


def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat().replace('+00:00', 'Z')


class Clock:
    def __init__(self):
        self.now = time.time()

    def __call__(self):
        return self.now


class WatcherTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = {'AXON_ACTIVITY_HOME': str(self.root / 'state'), 'CLAUDE_CONFIG_DIR': str(self.root / 'claude'),
               'CODEX_HOME': str(self.root / 'codex'), 'AXON_MOSQUITTO_PUB': str(self.root / 'no-mosquitto'),
               'AXON_SERVER': 'http://127.0.0.1:9', 'AXON_CONFIG_FILE': str(self.root / 'no-env'),
               'AXON_WATCH_AGENTS': 'claude,codex'}
        for key in list(env) + ['AXON_SOURCE', 'AXON_MACHINE', 'AXON_TRANSCRIPT', 'AXON_WATCH_TITLES']:
            self.addCleanup(self.restore, key, os.environ.get(key))
        os.environ.update(env)
        for key in ('AXON_SOURCE', 'AXON_MACHINE', 'AXON_TRANSCRIPT', 'AXON_WATCH_TITLES'):
            os.environ.pop(key, None)
        self.project = self.root / 'project'
        self.project.mkdir()
        # Project and branch come from the folder's checkout, exactly as for hooks.
        subprocess.run(['git', 'init', '-q', '-b', 'dev', str(self.project)], check=True)
        subprocess.run(['git', '-C', str(self.project), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                        'commit', '-q', '--allow-empty', '-m', 'root'], check=True)
        self.clock = Clock()
        self.open_claude, self.open_codex = set(), set()

    @staticmethod
    def restore(key, value):
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value

    def watcher(self):
        return watch.Watcher(clock=self.clock, claude_listing=lambda: set(self.open_claude),
                             codex_check=lambda thread: thread in self.open_codex)

    def events(self):
        path = self.root / 'state' / 'outbox.sqlite3'
        if not path.exists():
            return []
        with closing(sqlite3.connect(path)) as db:
            return [json.loads(p) for (p,) in db.execute('SELECT payload FROM outbox ORDER BY seq')]

    def kinds(self):
        return [e['kind'] for e in self.events()]

    def claude_file(self):
        path = self.root / 'claude' / 'projects' / '-project' / (CLAUDE_ID + '.jsonl')
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def claude(self, kind, at=None, **fields):
        line = {'type': kind, 'sessionId': CLAUDE_ID, 'cwd': str(self.project), 'gitBranch': 'main',
                'timestamp': iso(self.clock.now if at is None else at), **fields}
        return json.dumps(line) + '\n'

    def prompt(self, text, at=None):
        return self.claude('user', at, message={'role': 'user', 'content': text})

    def tool_use(self, name, at=None):
        return self.claude('assistant', at, message={'role': 'assistant', 'id': 'm1', 'stop_reason': None,
                           'content': [{'type': 'tool_use', 'name': name, 'input': {'command': SECRET}}],
                           'usage': {'input_tokens': 10, 'output_tokens': 5}})

    def reply(self, at=None):
        return self.claude('assistant', at, message={'role': 'assistant', 'id': 'm2', 'stop_reason': 'end_turn',
                           'content': [{'type': 'text', 'text': 'done ' + SECRET}],
                           'usage': {'input_tokens': 20, 'output_tokens': 7}})

    def append(self, path, *lines):
        with open(path, 'a') as handle:
            handle.write(''.join(lines))

    def test_claude_turn_reports_lifecycle_without_content(self):
        path = self.claude_file()
        self.append(path, self.prompt('please fix ' + SECRET), self.tool_use('Bash'), self.tool_use('Edit'),
                    json.dumps({'type': 'ai-title', 'sessionId': CLAUDE_ID, 'aiTitle': 'Fix the parser'}) + '\n',
                    self.reply())
        self.watcher().once()
        events = self.events()
        # The second tool call falls inside the heartbeat interval.
        self.assertEqual([e['kind'] for e in events], ['start', 'heartbeat', 'progress', 'waiting'])
        self.assertEqual(events[1]['data']['activity'], 'running tools')
        self.assertEqual(events[2]['data']['goal'], 'Fix the parser')
        self.assertEqual(events[3]['data']['tokens'], {'input': 30, 'cached': 0, 'output': 12})  # cumulative
        self.assertEqual(events[0]['data']['agent'], 'claude')
        self.assertNotIn(SECRET, json.dumps(events))
        self.assertNotIn(CLAUDE_ID, json.dumps(events))  # session ids are hashed, as from hooks

    def test_titles_can_stay_home(self):
        os.environ['AXON_WATCH_TITLES'] = '0'
        path = self.claude_file()
        self.append(path, self.prompt('go'), json.dumps({'type': 'ai-title', 'aiTitle': 'Private title'}) + '\n')
        self.watcher().once()
        self.assertNotIn('Private title', json.dumps(self.events()))

    def test_interrupt_and_wrappers(self):
        path = self.claude_file()
        self.append(path, self.prompt('go'), self.tool_use('Bash'), self.prompt('[Request interrupted by user for tool use]'),
                    self.prompt('<command-name>/clear</command-name>'))
        self.watcher().once()
        events = self.events()
        self.assertEqual([e['kind'] for e in events], ['start', 'heartbeat', 'waiting'])
        self.assertEqual(events[-1]['data']['activity'], 'interrupted')

    def test_quiet_file_starts_at_its_end(self):
        path = self.claude_file()
        old = self.clock.now - 3600
        self.append(path, self.prompt('old work', old), self.reply(old))
        os.utime(path, (old, old))
        watcher = self.watcher()
        watcher.once()
        self.assertEqual(self.events(), [])
        self.append(path, self.prompt('back again'))
        watcher.once()
        events = self.events()
        self.assertEqual([e['kind'] for e in events], ['progress'])
        self.assertEqual(events[0]['data']['project'], 'project')  # folder primed from the head

    def test_stale_lines_in_a_live_file_stay_out(self):
        path = self.claude_file()
        self.append(path, self.prompt('long ago', self.clock.now - 7200), self.reply(self.clock.now - 7100),
                    self.prompt('now'))
        self.watcher().once()
        self.assertEqual(self.kinds(), ['progress'])

    def test_partial_line_waits_for_the_rest(self):
        path = self.claude_file()
        line = self.prompt('go')
        self.append(path, line[:20])
        watcher = self.watcher()
        watcher.once()
        self.assertEqual(self.events(), [])
        self.append(path, line[20:])
        watcher.once()
        self.assertEqual(self.kinds(), ['start'])

    def test_offsets_survive_restart(self):
        path = self.claude_file()
        self.append(path, self.prompt('go'))
        self.watcher().once()
        self.append(path, self.reply())
        self.watcher().once()
        self.assertEqual(self.kinds(), ['start', 'waiting'])

    def test_codex_rollout(self):
        path = self.root / 'codex' / 'sessions' / '2026' / '12' / '08' / ('rollout-2026-12-08T10-00-00-%s.jsonl' % CODEX_ID)
        path.parent.mkdir(parents=True)
        at = iso(self.clock.now)
        lines = [{'type': 'session_meta', 'payload': {'id': CODEX_ID, 'cwd': str(self.project), 'git': {'branch': 'dev'}}},
                 {'type': 'event_msg', 'payload': {'type': 'task_started'}},
                 {'type': 'event_msg', 'payload': {'type': 'user_message', 'message': SECRET}},
                 {'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'shell', 'arguments': SECRET}},
                 {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {'total_token_usage':
                     {'input_tokens': 900, 'cached_input_tokens': 700, 'output_tokens': 35}}}},
                 {'type': 'event_msg', 'payload': {'type': 'task_complete'}},
                 {'type': 'event_msg', 'payload': {'type': 'user_message', 'message': 'more'}},
                 {'type': 'event_msg', 'payload': {'type': 'turn_aborted'}}]
        path.write_text(''.join(json.dumps({'timestamp': at, **line}) + '\n' for line in lines))
        self.watcher().once()
        events = self.events()
        self.assertEqual([e['kind'] for e in events], ['start', 'heartbeat', 'waiting', 'progress', 'waiting'])
        self.assertEqual(events[0]['data']['branch'], 'dev')
        self.assertEqual(events[1]['data']['activity'], 'running tools')
        self.assertEqual(events[2]['data']['tokens'], {'input': 900, 'cached': 700, 'output': 35})
        self.assertEqual(events[4]['data']['activity'], 'interrupted')
        self.assertEqual({e['data']['agent'] for e in events}, {'codex'})
        self.assertNotIn(SECRET, json.dumps(events))

    def codex_rollout(self, source, *lines):
        path = self.root / 'codex' / 'sessions' / '2026' / '12' / '08' / ('rollout-2026-12-08T10-00-00-%s.jsonl' % CODEX_ID)
        path.parent.mkdir(parents=True)
        meta = {'type': 'session_meta', 'payload': {'id': CODEX_ID, 'cwd': str(self.project), 'source': source}}
        path.write_text(''.join(json.dumps({'timestamp': iso(self.clock.now), **line}) + '\n' for line in (meta, *lines)))

    def test_codex_user_message_as_completed_item(self):
        # The shape current Codex writes: no user_message event, and a turn may use no tools.
        self.codex_rollout('vscode', {'type': 'event_msg', 'payload': {'type': 'task_started'}},
                           {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {
                               'type': 'UserMessage', 'content': [{'type': 'text', 'text': SECRET}]}}},
                           {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {'type': 'AgentMessage'}}},
                           {'type': 'event_msg', 'payload': {'type': 'task_complete'}})
        self.watcher().once()
        events = self.events()
        self.assertEqual([e['kind'] for e in events], ['start', 'waiting'])
        self.assertTrue(events[0]['data']['user_turn'])
        self.assertNotIn(SECRET, json.dumps(events))

    def test_codex_subagent_rollouts_are_not_sessions(self):
        self.codex_rollout({'subagent': {'other': 'guardian'}},
                           {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {'type': 'UserMessage'}}},
                           {'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'shell'}},
                           {'type': 'event_msg', 'payload': {'type': 'task_complete'}})
        self.watcher().once()
        self.assertEqual(self.events(), [])

    def test_claude_api_error_ends_the_turn(self):
        path = self.claude_file()
        self.append(path, self.prompt('go'), json.dumps({
            'type': 'assistant', 'timestamp': iso(self.clock.now), 'isApiErrorMessage': True,
            'message': {'model': '<synthetic>', 'stop_reason': 'stop_sequence',
                        'content': [{'type': 'text', 'text': 'Please run /login'}]}}) + '\n')
        self.watcher().once()
        self.assertEqual(self.kinds(), ['start', 'waiting'])

    def test_closed_only_after_seen_open(self):
        path = self.claude_file()
        self.append(path, self.prompt('go'), self.reply())
        watcher = self.watcher()
        watcher.once()
        self.clock.now += watch.LIVENESS_EVERY
        watcher.once()
        self.assertNotIn('stopped', self.kinds())  # never listed: the listing may not cover it
        self.open_claude.add(CLAUDE_ID)
        self.clock.now += watch.LIVENESS_EVERY
        watcher.once()
        self.assertEqual(self.kinds()[-1], 'heartbeat')  # idle but open keeps its lease
        self.open_claude.clear()
        self.clock.now += watch.LIVENESS_EVERY
        watcher.once()
        self.assertEqual(self.kinds()[-1], 'stopped')
        self.clock.now += watch.LIVENESS_EVERY
        watcher.once()
        self.assertEqual(self.kinds().count('stopped'), 1)

    def test_unavailable_listing_never_closes(self):
        path = self.claude_file()
        self.append(path, self.prompt('go'))
        self.open_claude.add(CLAUDE_ID)
        watcher = self.watcher()
        watcher.once()
        watcher.claude_listing = lambda: None
        self.clock.now += watch.LIVENESS_EVERY
        watcher.once()
        self.assertNotIn('stopped', self.kinds())

    def test_reports_plugin_hooks_left_installed(self):
        settings = self.root / 'claude' / 'settings.json'
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({'hooks': {'Stop': [{'hooks': [{'command':
                            'python3 /home/me/.local/share/axon/plugins/claude/hooks/run.py'}]}]}}))
        self.assertEqual(watch.plugin_hooks_present(), ['claude'])


if __name__ == '__main__':
    unittest.main()
