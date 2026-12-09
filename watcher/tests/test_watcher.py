from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
for package in ('watcher', 'runner', 'packages/python/axon_reporter', 'packages/python/axon_protocol'):
    sys.path.insert(0, str(ROOT / package))
from axon_watcher import reply, summary, watch

CLAUDE_ID = '11111111-2222-3333-4444-555555555555'
CODEX_ID = '019a0000-1111-7222-8333-944444444444'
SECRET = 'sk-ant-THISISAPROMPTSECRET1234567890'

SUMMARY = ('AXON_SUMMARY_URL', 'AXON_SUMMARY_MODEL', 'AXON_SUMMARY_KEY_FILE')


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
               'AXON_WATCH_AGENTS': 'claude,codex', 'AXON_CLAUDE_DESKTOP_HOME': str(self.root / 'desktop'),
               'HERMES_HOME': str(self.root / 'hermes'), 'XDG_DATA_HOME': str(self.root / 'data'),
               'PI_CODING_AGENT_DIR': str(self.root / 'pi')}
        for key in list(env) + ['AXON_SOURCE', 'AXON_MACHINE', 'AXON_TRANSCRIPT', 'AXON_WATCH_TITLES', *SUMMARY]:
            self.addCleanup(self.restore, key, os.environ.get(key))
        os.environ.update(env)
        for key in ('AXON_SOURCE', 'AXON_MACHINE', 'AXON_TRANSCRIPT', 'AXON_WATCH_TITLES', *SUMMARY):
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

    def goals(self, *prompts):
        path = self.claude_file()
        self.append(path, *(self.prompt(text) for text in prompts))
        self.watcher().once()
        return [e['data'].get('goal') for e in self.events()]

    def test_untitled_session_goes_by_its_first_real_prompt(self):
        long = 'please look at the parser and tell me why the third test fails on linux but never on the mac'
        self.assertEqual(self.goals('hi', '\n## ' + long + '\nmore ' + SECRET, 'now something else entirely, please'),
                         ['hi', 'please look at the parser and tell me why the third test fails on linux but…', None])

    def test_opening_words_are_masked_before_they_are_cut(self):
        goal, = self.goals('x' * 60 + ' use ' + SECRET + ' password=hunter2hunter2')
        self.assertNotIn('sk-ant', goal)
        self.assertNotIn('hunter2', goal)

    def test_titles_made_by_apps_are_masked_too(self):
        self.desktop_title('Change the dashboard password to blue-canoe')
        self.append(self.claude_file(), self.prompt('set the PIN for the door to 4471 please'),
                    json.dumps({'type': 'ai-title', 'aiTitle': 'Why the api key is ' + SECRET}) + '\n')
        self.watcher().once()
        sent = json.dumps(self.events())
        self.assertIn('Change the dashboard password to [redacted]', sent)
        for secret in ('blue-canoe', '4471', SECRET):
            self.assertNotIn(secret, sent)

    def test_opening_words_can_stay_home(self):
        os.environ['AXON_WATCH_TITLES'] = 'app'
        self.append(self.claude_file(), json.dumps({'type': 'ai-title', 'aiTitle': 'Made by the app'}) + '\n')
        self.assertEqual(self.goals('private words in here'), ['Made by the app'])

    def test_folder_outside_git_is_still_a_place(self):
        folder = self.root / 'notes'
        folder.mkdir()
        self.append(self.claude_file(), self.prompt('go').replace(str(self.project), str(folder)))
        self.watcher().once()
        data = self.events()[0]['data']
        self.assertEqual((data['project'], data['topic']), ('', 'notes'))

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

    def test_codex_thread_name_is_the_goal(self):
        self.codex_rollout('vscode', {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {'type': 'UserMessage'}}},
                           {'type': 'event_msg', 'payload': {'type': 'task_complete'}})
        watcher = self.watcher()
        watcher.once()
        self.assertEqual(self.kinds(), ['start', 'waiting'])
        index = self.root / 'codex' / 'session_index.jsonl'
        index.write_text(json.dumps({'id': CODEX_ID, 'thread_name': 'First name'}) + '\n{"id": "half')
        self.clock.now += watch.TITLES_EVERY
        watcher.once()
        watcher.once()
        events = self.events()
        self.assertEqual([e['kind'] for e in events], ['start', 'waiting', 'progress'])  # named once
        self.assertEqual(events[2]['data']['goal'], 'First name')
        self.assertNotIn('state', events[2]['data'])       # still waiting
        self.assertEqual(events[2]['at'], events[1]['at'])  # and no fresher than its last report
        index.write_text(''.join(json.dumps({'id': CODEX_ID, 'thread_name': n}) + '\n' for n in ('First name', 'Renamed')))
        self.clock.now += watch.TITLES_EVERY
        watcher.once()
        self.assertEqual(self.events()[-1]['data']['goal'], 'Renamed')

    def desktop_title(self, title):
        path = self.root / 'desktop' / 'claude-code-sessions' / 'a' / 'b' / 'local_1.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'cliSessionId': CLAUDE_ID, 'title': title, 'other': SECRET}))

    def test_desktop_title_wins_over_the_transcript(self):
        self.desktop_title('Named in the app')
        path = self.claude_file()
        self.append(path, self.prompt('go'))
        watcher = self.watcher()
        watcher.once()
        self.append(path, json.dumps({'type': 'ai-title', 'sessionId': CLAUDE_ID, 'aiTitle': 'Generated'}) + '\n')
        self.clock.now += watch.TITLES_EVERY
        watcher.once()
        self.assertEqual([e['data'].get('goal') for e in self.events()], ['go', 'Named in the app'])
        self.assertNotIn(SECRET, json.dumps(self.events()))

    def test_app_titles_can_stay_home(self):
        os.environ['AXON_WATCH_TITLES'] = '0'
        self.desktop_title('Private title')
        self.append(self.claude_file(), self.prompt('go'))
        self.watcher().once()
        self.assertEqual(self.kinds(), ['start'])

    def test_pi_session(self):
        os.environ['AXON_WATCH_AGENTS'] = 'pi'
        path = self.root / 'pi' / 'sessions' / '--project--' / '2026-12-08T10-00-00-000Z_pi-1.jsonl'
        path.parent.mkdir(parents=True)
        usage = {'input': 10, 'cacheRead': 100, 'cacheWrite': 5, 'output': 7}
        def message(role, **fields):
            return {'type': 'message', 'message': {'role': role, **fields}}
        lines = [{'type': 'session', 'id': 'pi-1', 'cwd': str(self.project)}, message('system', content=SECRET),
                 message('user', content=[{'type': 'text', 'text': SECRET}]),
                 message('assistant', stopReason='toolUse', usage=usage,
                         content=[{'type': 'toolCall', 'name': 'bash', 'arguments': {'command': SECRET}}]),
                 message('toolResult', toolName='bash', content=[{'type': 'text', 'text': SECRET}]),
                 {'type': 'session_info', 'name': 'Tidy the parser'},
                 message('assistant', stopReason='stop', usage=usage, content=[{'type': 'text', 'text': SECRET}]),
                 message('user', content='again'), message('assistant', stopReason='aborted', content=[])]
        path.write_text(''.join(json.dumps({'timestamp': iso(self.clock.now), **line}) + '\n' for line in lines))
        self.watcher().once()
        events = self.events()
        self.assertEqual([e['kind'] for e in events], ['start', 'heartbeat', 'progress', 'waiting', 'progress', 'waiting'])
        self.assertEqual(events[1]['data']['activity'], 'running tools')
        self.assertEqual(events[2]['data']['goal'], 'Tidy the parser')
        self.assertEqual(events[3]['data']['tokens'], {'input': 230, 'cached': 200, 'output': 14})
        self.assertEqual(events[5]['data']['activity'], 'interrupted')
        self.assertEqual(events[0]['data']['project'], 'project')
        self.assertNotIn(SECRET, json.dumps(events))

    def database(self, agent, *path):
        os.environ['AXON_WATCH_AGENTS'] = agent
        path = self.root.joinpath(*path)
        path.parent.mkdir(parents=True)
        db = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(db.close)
        db.execute('PRAGMA journal_mode=WAL')
        return db

    def test_hermes_database(self):
        db = self.database('hermes', 'hermes', 'state.db')
        db.execute("""CREATE TABLE sessions(id TEXT PRIMARY KEY, source TEXT, cwd TEXT, title TEXT, started_at REAL, ended_at REAL,
                      input_tokens INT, cache_read_tokens INT, cache_write_tokens INT, output_tokens INT)""")
        db.execute("""CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, finish_reason TEXT,
                      tool_calls TEXT, display_kind TEXT, timestamp REAL)""")
        now = self.clock.now
        for name, source in (('h1', 'local'), ('job', 'cron'), ('sub', 'subagent')):
            db.execute('INSERT INTO sessions VALUES(?,?,?,NULL,?,NULL,10,100,0,7)', (name, source, str(self.project), now - 5))
        def say(session, role, finish=None, tools=None, kind=None, at=now):
            db.execute('INSERT INTO messages(session_id,role,content,finish_reason,tool_calls,display_kind,timestamp) VALUES(?,?,?,?,?,?,?)',
                       (session, role, 'fix ' + SECRET, finish, tools, kind, at))
        call = json.dumps([{'function': {'name': 'terminal', 'arguments': SECRET}}])
        say('h1', 'user', at=now - 4000)  # history
        for session in ('job', 'sub', 'h1'):
            say(session, 'user')
            say(session, 'assistant', 'tool_calls', call)
        watcher = self.watcher()
        watcher.once()
        self.assertEqual([(e['kind'], e['data'].get('activity'), e['data'].get('goal')) for e in self.events()],
                         [('progress', 'working', None), ('heartbeat', 'running tools', None),
                          ('progress', None, 'fix [redacted]')])  # untitled: named by its first prompt
        watcher.once()
        self.assertEqual(len(self.events()), 3)  # unchanged database, nothing repeated
        say('h1', 'tool')
        say('h1', 'assistant', 'stop')
        say('h1', 'user', kind='internal_notification')
        db.execute("UPDATE sessions SET title='Fix the gateway · e0c9a8e25b11' WHERE id='h1'")
        watcher = self.watcher()  # the cursor survives a restart
        watcher.once()
        events = self.events()[3:]
        self.assertEqual([e['kind'] for e in events], ['waiting', 'progress'])
        self.assertEqual(events[0]['data']['tokens'], {'input': 110, 'cached': 100, 'output': 7})
        self.assertEqual(events[1]['data']['goal'], 'Fix the gateway')
        db.execute('UPDATE sessions SET ended_at=?', (now + 1,))
        watcher.once()
        watcher.once()
        self.assertEqual(self.kinds()[5:], ['stopped'])
        self.assertNotIn(SECRET, json.dumps(self.events()))

    def opencode(self, table):
        db = self.database('opencode', 'data', 'opencode', 'opencode.db')
        db.execute("""CREATE TABLE %s(id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT, title TEXT, time_created INT, time_updated INT,
                      tokens_input INT, tokens_cache_read INT, tokens_cache_write INT, tokens_output INT)""" % table)
        ms = int(self.clock.now * 1000)
        for name, parent in (('o1', None), ('child', 'o1')):
            db.execute('INSERT INTO %s VALUES(?,?,?,?,?,?,10,100,0,7)' % table,
                       (name, parent, str(self.project), 'New session - 2026', ms - 5000, ms))
        return db, ms

    def check_opencode(self, db, table, finish):
        watcher = self.watcher()
        watcher.once()
        self.assertEqual([(e['kind'], e['data']['activity']) for e in self.events()],
                         [('start', 'working'), ('heartbeat', 'running tools')])
        finish()
        db.execute("UPDATE %s SET title='Explain the repo'" % table)
        watcher.once()
        watcher.once()
        events = self.events()[2:]
        self.assertEqual([e['kind'] for e in events], ['waiting', 'progress'])
        self.assertEqual(events[0]['data']['tokens'], {'input': 110, 'cached': 100, 'output': 7})
        self.assertEqual(events[1]['data']['goal'], 'Explain the repo')
        self.assertNotIn(SECRET, json.dumps(self.events()))

    def test_opencode_v2_database(self):
        db, ms = self.opencode('session_v2')
        db.execute('CREATE TABLE session_message(id TEXT, session_id TEXT, type TEXT, seq INT, time_created INT, time_updated INT, data TEXT)')
        def add(session, seq, kind, data):
            db.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?,?)', ('m%d' % seq, session, kind, seq, ms + seq, ms + seq, json.dumps(data)))
        for session in ('child', 'o1'):
            add(session, 1, 'user', {'text': SECRET})
            add(session, 2, 'assistant', {'content': [{'type': 'text', 'text': SECRET}, {'type': 'tool', 'name': 'shell', 'state': {'input': SECRET}}]})
        def finish():
            add('o1', 3, 'assistant', {'finish': 'stop', 'content': []})
            add('o1', 4, 'idle', {'outcome': 'succeeded'})
        self.clock.now += 1
        self.check_opencode(db, 'session_v2', finish)

    def test_opencode_v1_database(self):
        db, ms = self.opencode('session')
        db.execute('CREATE TABLE message(id TEXT, session_id TEXT, time_created INT, time_updated INT, data TEXT)')
        db.execute('CREATE TABLE part(id TEXT, message_id TEXT, data TEXT)')
        def add(key, at, data):
            db.execute('INSERT INTO message VALUES(?,?,?,?,?)', (key, 'o1', ms + at, ms + at, json.dumps(data)))
        add('m1', 1, {'role': 'user', 'summary': SECRET})
        add('m2', 2, {'role': 'assistant'})
        db.execute('INSERT INTO part VALUES(?,?,?)', ('p1', 'm2', json.dumps({'type': 'tool', 'tool': 'bash', 'state': {'input': SECRET}})))
        self.clock.now += 1
        self.check_opencode(db, 'session', lambda: add('m3', 3, {'role': 'assistant', 'finish': 'stop'}))

    def test_two_generations_of_opencode_in_one_database(self):
        db, ms = self.opencode('session')
        db.execute('CREATE TABLE message(id TEXT, session_id TEXT, time_created INT, time_updated INT, data TEXT)')
        db.execute('CREATE TABLE part(id TEXT, message_id TEXT, data TEXT)')
        db.execute('INSERT INTO message VALUES(?,?,?,?,?)', ('m1', 'o1', ms + 1, ms + 1, json.dumps({'role': 'user'})))
        db.execute('CREATE TABLE session_v2 AS SELECT * FROM session WHERE 0')
        db.execute('CREATE TABLE session_message(id TEXT, session_id TEXT, type TEXT, seq INT, time_created INT, time_updated INT, data TEXT)')
        db.execute("INSERT INTO session_v2 SELECT 'o2', NULL, directory, 'Newer', time_created, time_updated, 1, 1, 1, 1 FROM session WHERE id='o1'")
        db.execute("INSERT INTO session_message VALUES('n1','o2','user',1,?,?,'{}')", (ms + 1, ms + 1))
        self.clock.now += 1
        self.watcher().once()
        self.assertEqual(len({e['session'] for e in self.events() if e['kind'] == 'start'}), 2)

    def test_replies_are_off_without_the_setting_and_a_credential(self):
        said = []
        log = lambda *words: said.append(' '.join(map(str, words)))
        with patch.dict(os.environ, {'AXON_WATCH_REPLY': '', 'AXON_HOST_CREDENTIAL_FILE': str(self.root / 'none')}):
            self.assertIsNone(reply.start(log))
            self.assertEqual(said, [])
            os.environ['AXON_WATCH_REPLY'] = 'pi, zelda'
            self.assertEqual(reply.agents(), ['pi'])
            self.assertIsNone(reply.start(log))
            self.assertIn('no credential', said[-1])
            (self.root / 'none').write_text('secret')
            with patch.object(reply, 'loop') as loop:
                reply.start(log).join()
            self.assertEqual(loop.call_args.args[:2], (['pi'], 'secret'))

    def test_unknown_schema_is_skipped(self):
        db = self.database('hermes', 'hermes', 'state.db')
        db.execute('CREATE TABLE other(id)')
        watcher = self.watcher()
        watcher.once()
        watcher.once()
        self.assertEqual(self.events(), [])
        self.assertEqual(len(watcher.complaints), 1)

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

    # -- summaries ---------------------------------------------------------------------------

    def model(self, *answers):
        """An endpoint that gives these answers in turn (the last one repeats); returns the requests it got."""
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(handler):
                body = json.loads(handler.rfile.read(int(handler.headers['Content-Length'])))
                requests.append((handler.path, handler.headers.get('Authorization'), body))
                answer = answers[min(len(requests), len(answers)) - 1]
                code, text = answer if isinstance(answer, tuple) else (200, answer)
                out = json.dumps({'choices': [{'message': {'content': text}}]}).encode()
                handler.send_response(code)
                handler.send_header('Content-Length', str(len(out)))
                handler.end_headers()
                handler.wfile.write(out)

            def log_message(self, *_):
                pass

        server = HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        os.environ.update(AXON_SUMMARY_URL='http://127.0.0.1:%d/v1/' % server.server_port, AXON_SUMMARY_MODEL='small')
        return requests

    def settle(self, watcher):
        """One pass that asks, the answer, and one that reports it."""
        watcher.once()
        watcher.summarizer.jobs.join()
        watcher.once()

    @staticmethod
    def says(status, title='', **more):
        return 'Sure:\n' + json.dumps({'status': status, 'title': title, **more})

    def described(self):
        return [(e['kind'], k, e['data'][k]) for e in self.events() for k in ('step', 'goal') if k in e['data']]

    def test_no_endpoint_no_summaries(self):
        self.assertIsNone(self.watcher().summarizer)
        os.environ['AXON_SUMMARY_URL'] = 'http://127.0.0.1:9/v1'  # a model has to be named too
        self.assertIsNone(self.watcher().summarizer)

    def test_summary_names_and_describes_a_waiting_session(self):
        requests = self.model(self.says('Parser fixed, password is hunter2.', 'Parser fix'))
        key = self.root / 'key'
        key.write_text('abc\n')
        os.environ['AXON_SUMMARY_KEY_FILE'] = str(key)
        self.append(self.claude_file(), self.prompt('fix the parser with ' + SECRET), self.tool_use('Bash'),
                    self.tool_use('Bash'), self.reply())
        watcher = self.watcher()
        self.settle(watcher)
        self.settle(watcher)
        (path, auth, body), = requests  # asked once: nothing happened since
        self.assertEqual((path, auth, body['model']), ('/v1/chat/completions', 'Bearer abc', 'small'))
        sent = json.dumps(body)
        self.assertIn('fix the parser with [redacted]', sent)
        self.assertIn('TOOLS USED: Bash x2', sent)
        self.assertNotIn('sk-ant', sent)  # in the prompt, the reply and the tool's arguments
        self.assertEqual(self.described()[1:], [('heartbeat', 'step', 'Parser fixed, password is [redacted]'),
                                                ('progress', 'goal', 'Parser fix')])
        waiting = next(e for e in self.events() if e['kind'] == 'waiting')
        self.assertEqual(self.events()[-1]['at'], waiting['at'])  # not activity

    def test_long_turn_is_summarized_as_it_goes_and_a_new_turn_clears_the_line(self):
        requests = self.model(self.says('Reading'), self.says('Testing'), self.says('Done'))
        # In the past: the protocol refuses times ahead of the real clock. Whole: lines round to microseconds.
        self.clock.now = int(self.clock.now) - 600
        path, watcher = self.claude_file(), self.watcher()
        self.append(path, self.prompt('fix the parser in this repo'), self.tool_use('Read'))
        self.settle(watcher)
        self.assertEqual(requests, [])  # too early to say
        self.clock.now += watch.SUMMARY_FIRST
        self.settle(watcher)
        self.clock.now += watch.SUMMARY_EVERY - 1
        self.append(path, self.tool_use('Bash', self.clock.now - 60))
        self.settle(watcher)
        self.assertEqual(len(requests), 1)
        self.clock.now += 1
        self.settle(watcher)
        self.append(path, self.reply(self.clock.now - 30))
        self.settle(watcher)
        self.append(path, self.prompt('and the lexer', self.clock.now - 20))
        watcher.once()
        self.assertEqual([v for _, k, v in self.described() if k == 'step'], ['Reading', 'Testing', 'Done', ''])

    def test_an_open_session_gets_a_line_however_long_it_waits(self):
        self.clock.now -= 2 * watch.STALE
        self.append(self.claude_file(), self.prompt('fix the parser in this repo'), self.reply())
        self.open_claude.add(CLAUDE_ID)
        self.watcher().once()  # before a model was configured
        requests = self.model(self.says('Parser fixed'))
        self.clock.now += 2 * watch.STALE - 5
        self.settle(self.watcher())
        self.assertEqual(len(requests), 1)
        self.assertIn(('heartbeat', 'step', 'Parser fixed'), self.described())

    def test_a_question_is_told_from_a_finished_turn(self):
        self.model(self.says('Needs a choice', needs_answer=True), self.says('All done', needs_answer='yes'))
        path, watcher = self.claude_file(), self.watcher()
        self.append(path, self.prompt('fix the parser in this repo', self.clock.now - 9), self.reply(self.clock.now - 8))
        self.settle(watcher)
        self.append(path, self.prompt('the first', self.clock.now - 7), self.reply(self.clock.now - 6))
        self.settle(watcher)
        self.assertEqual([(e['data']['step'], e['data'].get('needs_you')) for e in self.events() if 'step' in e['data']],
                         [('Needs a choice', True), ('', None), ('All done', False)])
        self.assertTrue(all(e['data']['watched'] for e in self.events()))

    def test_an_answer_about_an_earlier_turn_is_dropped(self):
        self.model(self.says('Old news', 'Old'))
        path, watcher = self.claude_file(), self.watcher()
        self.append(path, self.prompt('fix the parser in this repo', self.clock.now - 9), self.reply(self.clock.now - 8))
        watcher.once()
        watcher.summarizer.jobs.join()
        self.append(path, self.prompt('next'))
        watcher.once()
        self.assertNotIn('Old', json.dumps(self.events()))

    def test_titles_follow_the_conversation_at_the_end_of_a_turn(self):
        self.model(self.says('Reading the parser', 'Mid-turn idea'), self.says('Parser fixed', 'Fix the parser'),
                   self.says('Docs written', 'Fix the parser'), self.says('Lint clean', 'Lint the repo'))
        path, watcher = self.claude_file(), self.watcher()
        self.clock.now = int(self.clock.now) - 600
        self.append(path, self.prompt('hi there', self.clock.now), json.dumps({'type': 'ai-title', 'aiTitle': 'Friendly greeting'}) + '\n')
        self.clock.now += watch.SUMMARY_FIRST
        self.settle(watcher)  # working: the line changes, the title waits
        self.append(path, self.reply(self.clock.now))
        self.settle(watcher)
        for text in ('now write the docs', 'and lint it all'):
            self.clock.now += 5
            self.append(path, self.prompt(text, self.clock.now), self.reply(self.clock.now + 1))
            self.settle(watcher)
        self.assertEqual([v for _, k, v in self.described() if k == 'goal'], ['hi there', 'Friendly greeting', 'Fix the parser', 'Lint the repo'])

    def test_a_name_someone_chose_stays(self):
        self.model(self.says('Parser fixed', 'Made up'), self.says('Docs written', 'Made up again'))
        self.desktop_title('First title')
        path, watcher = self.claude_file(), self.watcher()
        self.append(path, self.prompt('fix it'), self.reply())
        self.settle(watcher)
        self.desktop_title('Renamed by me')
        self.clock.now += watch.TITLES_EVERY
        self.append(path, self.prompt('docs'), self.reply())
        self.settle(watcher)
        goals = [v for _, k, v in self.described() if k == 'goal']
        self.assertEqual(goals[-1], 'Renamed by me')
        self.assertNotIn('Made up again', goals)

    def test_a_failing_model_never_stops_reports_and_is_retried_later(self):
        requests = self.model((500, ''), 'no json here', self.says('Parser fixed'))
        path, watcher = self.claude_file(), self.watcher()
        self.append(path, self.prompt('fix the parser in this repo'), self.reply())
        self.settle(watcher)
        self.settle(watcher)
        self.assertEqual(len(requests), 1)  # left alone for a while
        self.clock.now += watch.SUMMARY_RETRY
        self.settle(watcher)
        self.assertEqual(len(requests), 2)
        self.assertEqual(self.kinds(), ['start', 'waiting'])
        self.clock.now += watch.SUMMARY_RETRY
        self.settle(watcher)
        self.assertEqual(self.described()[-1], ('heartbeat', 'step', 'Parser fixed'))

    def test_endpoint_without_the_thinking_switch(self):
        requests = self.model((400, ''), '<think>{hm}</think>' + self.says('Parser fixed'))
        self.append(self.claude_file(), self.prompt('fix the parser in this repo'), self.reply())
        self.settle(self.watcher())
        self.assertEqual(['chat_template_kwargs' in body for _, _, body in requests], [True, False])
        self.assertEqual(self.described()[-1], ('heartbeat', 'step', 'Parser fixed'))

    def test_context_keeps_the_newest_words_within_bounds(self):
        found = [('user', 'first')] + [('assistant', '%d ' % i + 'word ' * 400) for i in range(20)] + [('tool', 'Bash'), ('user', 'last')]
        text = summary.context(found)
        self.assertTrue(text.endswith('TOOLS USED: Bash\n\n' + summary.TURN + '\n\nOWNER: last'))
        found += [('assistant', 'a frog joke'), ('user', 'older?')][:1]
        self.assertTrue(summary.context(found).endswith(summary.TURN + '\n\nOWNER: last\n\nAGENT: a frog joke'))
        self.assertNotIn('first', text)
        self.assertLess(len(text), summary.CONTEXT + 500)
        self.assertEqual(summary.context([('tool', 'Bash')]), '')

    def test_entries_of_codex_and_pi(self):
        def item(kind, **payload):
            return {'type': kind, 'payload': payload}
        lines = [item('response_item', type='message', role='user', content=[{'type': 'input_text', 'text': 'injected'}]),
                 item('event_msg', type='item_completed', item={'type': 'UserMessage', 'content': [{'type': 'text', 'text': 'go'}]}),
                 item('response_item', type='reasoning', content='hidden'),
                 item('response_item', type='function_call', name='shell', arguments='hidden'),
                 item('response_item', type='message', role='assistant', content=[{'type': 'output_text', 'text': 'done'}])]
        self.assertEqual([e for line in lines for e in summary.codex_entries(line)],
                         [('user', 'go'), ('tool', 'shell'), ('assistant', 'done')])
        line = {'type': 'message', 'message': {'role': 'assistant', 'content': [
            {'type': 'thinking', 'thinking': 'hidden'}, {'type': 'text', 'text': 'look'}, {'type': 'toolCall', 'name': 'bash', 'arguments': {}}]}}
        self.assertEqual(list(summary.pi_entries(line)), [('assistant', 'look'), ('tool', 'bash')])

    def test_entries_of_databases(self):
        db = self.database('hermes', 'hermes', 'state.db')
        db.execute('CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, tool_calls TEXT, display_kind TEXT)')
        call = json.dumps([{'function': {'name': 'terminal', 'arguments': 'hidden'}}])
        db.executemany('INSERT INTO messages(session_id,role,content,tool_calls,display_kind) VALUES(?,?,?,?,?)', [
            ('h1', 'user', 'go', None, None), ('h1', 'user', 'hidden', None, 'notice'), ('h1', 'assistant', '', call, None),
            ('h1', 'tool', 'hidden', None, None), ('other', 'user', 'hidden', None, None), ('h1', 'assistant', 'done', None, None)])
        self.assertEqual(summary.entries('hermes', str(self.root / 'hermes/state.db') + '#h1', 'h1'),
                         [('user', 'go'), ('assistant', ''), ('tool', 'terminal'), ('assistant', 'done')])
        db, _ = self.opencode('session_v2')
        key = str(self.root / 'data/opencode/opencode.db') + '#o1'
        parts = [{'type': 'reasoning', 'text': 'hidden'}, {'type': 'text', 'text': 'look'}, {'type': 'tool', 'name': 'shell', 'state': {'output': 'hidden'}}]
        want = [('user', 'go'), ('assistant', 'look'), ('tool', 'shell')]
        db.execute('CREATE TABLE session_message(session_id TEXT, type TEXT, seq INT, data TEXT)')
        db.execute('INSERT INTO session_message VALUES(?,?,?,?)', ('o1', 'user', 1, json.dumps({'text': 'go'})))
        db.execute('INSERT INTO session_message VALUES(?,?,?,?)', ('o1', 'assistant', 2, json.dumps({'content': parts})))
        self.assertEqual(summary.entries('opencode', key, 'o1'), want)
        db.execute('DROP TABLE session_v2')
        db.execute('CREATE TABLE message(id TEXT, session_id TEXT, time_created INT, data TEXT)')
        db.execute('CREATE TABLE part(id TEXT, message_id TEXT, data TEXT)')
        for n, role, found in ((1, 'user', [{'type': 'text', 'text': 'go'}]), (2, 'assistant', [*parts[:2], {'type': 'tool', 'tool': 'shell'}])):
            db.execute('INSERT INTO message VALUES(?,?,?,?)', ('m%d' % n, 'o1', n, json.dumps({'role': role})))
            for i, part in enumerate(found):
                db.execute('INSERT INTO part VALUES(?,?,?)', ('p%d%d' % (n, i), 'm%d' % n, json.dumps(part)))
        self.assertEqual(summary.entries('opencode', key, 'o1'), want)


if __name__ == '__main__':
    unittest.main()
