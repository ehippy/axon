import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
for package in ('watcher', 'runner', 'packages/python/axon_reporter', 'packages/python/axon_protocol'):
    sys.path.insert(0, str(ROOT / package))
from axon_watcher import media, watch

SESSION = '11111111-2222-3333-4444-555555555555'
PNG = b'\x89PNG\r\n\x1a\n' + b'\0' * 32


def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat().replace('+00:00', 'Z')


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class MediaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = {'AXON_ACTIVITY_HOME': str(self.root / 'state'), 'CLAUDE_CONFIG_DIR': str(self.root / 'claude'),
               'AXON_MOSQUITTO_PUB': str(self.root / 'none'), 'AXON_SERVER': 'http://127.0.0.1:9',
               'AXON_CONFIG_FILE': str(self.root / 'no-env'), 'AXON_WATCH_AGENTS': 'claude',
               'AXON_CLAUDE_DESKTOP_HOME': str(self.root / 'desktop'), 'AXON_MEDIA': 'shared,screenshots'}
        for key in env:
            self.addCleanup(self.restore, key, os.environ.get(key))
        os.environ.update(env)
        self.project = self.root / 'project'; self.project.mkdir()
        self.clock = Clock(__import__("time").time())
        self.sent = []
        self.ferry = media.Ferry({'shared', 'screenshot'}, 'cred', lambda *words: None, clock=self.clock,
                                 send=lambda server, source, key, credential, body: self.sent.append(body) or True, background=False)
        self.path = self.root / 'claude' / 'projects' / '-project' / (SESSION + '.jsonl')
        self.path.parent.mkdir(parents=True)
        self.n = 0

    @staticmethod
    def restore(key, value):
        os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)

    def line(self, kind, content, at=None, **fields):
        self.n += 1
        return json.dumps({'type': kind, 'uuid': 'u%d' % self.n, 'sessionId': SESSION, 'cwd': str(self.project),
                           'timestamp': iso(self.clock.now if at is None else at),
                           'message': {'role': kind, 'content': content, **fields}}) + '\n'

    def screenshot(self, data=PNG, at=None):
        image = {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': base64.b64encode(data).decode()}}
        return self.line('user', [{'type': 'tool_result', 'tool_use_id': 't', 'content': [image]}], at)

    def share(self, *files, caption='', at=None):
        return self.line('assistant', [{'type': 'tool_use', 'id': 'tu%d' % self.n, 'name': 'SendUserFile',
                                         'input': {'files': list(files), 'caption': caption}}], at)

    def prompt(self, at=None):
        return self.line('user', 'look at the page', at)

    def done(self, at=None):
        return self.line('assistant', [{'type': 'text', 'text': 'done'}], at, stop_reason='end_turn')

    def write(self, *lines):
        with open(self.path, 'a') as handle:
            handle.write(''.join(lines))

    def drain(self):
        while not self.ferry.queue.empty():
            self.ferry.deliver(self.ferry.queue.get())

    def watcher(self):
        return watch.Watcher(clock=self.clock, claude_listing=lambda: set(), codex_check=lambda t: False, ferry=self.ferry)

    def test_shared_files_go_with_their_caption_and_others_stay(self):
        (self.project / 'after.png').write_bytes(PNG)
        (self.root / 'notes.txt').write_text('secret')
        watcher = self.watcher()
        self.write(self.prompt(), self.share('after.png', str(self.root / 'notes.txt'), str(self.root / 'gone.png'),
                                             caption='after the fix: token sk-ant-THISISAPROMPTSECRET1234567890'))
        watcher.once(); self.drain()
        self.assertEqual(len(self.sent), 1)
        self.assertEqual((self.sent[0]['kind'], self.sent[0]['name']), ('shared', 'after.png'))
        self.assertEqual(base64.b64decode(self.sent[0]['data']), PNG)
        self.assertIn('after the fix', self.sent[0]['caption'])
        self.assertNotIn('THISISAPROMPTSECRET', self.sent[0]['caption'])

    def test_screenshots_go_at_most_once_a_minute_and_the_last_at_turn_end(self):
        watcher = self.watcher()
        self.write(self.prompt(), self.screenshot(PNG + b'1'), self.screenshot(PNG + b'2'))
        watcher.once(); self.drain()
        self.assertEqual([base64.b64decode(b['data'])[-1:] for b in self.sent], [b'1'])  # the first, then holding
        self.clock.now += 10
        self.write(self.screenshot(PNG + b'3'))
        watcher.once(); self.drain()
        self.assertEqual(len(self.sent), 1)
        self.clock.now += 5
        self.write(self.done())
        watcher.once(); self.drain()
        self.assertEqual([base64.b64decode(b['data'])[-1:] for b in self.sent], [b'1', b'3'])  # the newest, not 2

    def test_a_quiet_session_still_sends_its_last_screenshot(self):
        watcher = self.watcher()
        self.write(self.prompt(), self.screenshot(PNG + b'1'), self.screenshot(PNG + b'2'))
        watcher.once(); self.drain()
        self.clock.now += media.SCREENSHOT_EVERY
        watcher.once(); self.drain()
        self.assertEqual([base64.b64decode(b['data'])[-1:] for b in self.sent], [b'1', b'2'])

    def test_history_is_never_ferried(self):
        (self.project / 'old.png').write_bytes(PNG)
        watcher = self.watcher()
        old = self.clock.now - 3600
        self.write(self.prompt(old), self.share('old.png', at=old), self.screenshot(at=old))
        watcher.once(); self.drain()
        self.assertEqual(self.sent, [])

    def test_only_the_kinds_asked_for(self):
        self.ferry.wanted = {'shared'}
        watcher = self.watcher()
        self.write(self.prompt(), self.screenshot())
        watcher.once(); self.drain()
        self.assertEqual(self.sent, [])
        os.environ['AXON_MEDIA'] = 'all'
        self.assertEqual(media.kinds(), {'shared', 'screenshot'})
        os.environ['AXON_MEDIA'] = ''
        self.assertEqual(media.kinds(), set())
        self.assertIsNone(media.Ferry.configured(lambda *w: None))

    def test_hermes_shares_and_pictures_sent_to_it_go_but_its_text_does_not(self):
        os.environ.update({'AXON_WATCH_AGENTS': 'hermes', 'HERMES_HOME': str(self.root / 'hermes')})
        (self.root / 'hermes').mkdir()
        db = sqlite3.connect(self.root / 'hermes' / 'state.db', isolation_level=None); self.addCleanup(db.close)
        db.execute("""CREATE TABLE sessions(id TEXT PRIMARY KEY, source TEXT, cwd TEXT, title TEXT, started_at REAL, ended_at REAL,
                      input_tokens INT, cache_read_tokens INT, cache_write_tokens INT, output_tokens INT)""")
        db.execute("""CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, finish_reason TEXT,
                      tool_calls TEXT, display_kind TEXT, timestamp REAL)""")
        now = self.clock.now
        db.execute("INSERT INTO sessions VALUES('h1','local',?,'Morning',?,NULL,0,0,0,0)", (str(self.project), now - 5))
        pick, sent, notes = self.project / 'pick 1.jpg', self.root / 'upload.png', self.root / 'notes.txt'
        for path in (pick, sent):
            path.write_bytes(PNG)
        notes.write_text('secret')
        def say(role, content, kind=None, tools=None):
            db.execute('INSERT INTO messages(session_id,role,content,tool_calls,display_kind,timestamp) VALUES(?,?,?,?,?,?)',
                       ('h1', role, content, tools, kind, now))
        say('user', 'fix plz\n@image:%s' % sent)
        say('user', '[MEDIA: nothing playing]\nMEDIA:%s' % pick, kind='hook')  # a notice Hermes wrote itself
        say('tool', 'MEDIA:%s' % pick)
        say('assistant', 'Here it is sk-ant-THISISAPROMPTSECRET1234567890\n\nMEDIA:%s\nMEDIA: %s' % (pick, notes))
        watch.Watcher(clock=self.clock, claude_listing=lambda: set(), codex_check=lambda t: False, ferry=self.ferry).once()
        self.drain()
        self.assertEqual(sorted(b['name'] for b in self.sent), ['pick 1.jpg', 'upload.png'])
        self.assertTrue(all(b['kind'] == 'shared' and not b.get('caption') for b in self.sent))
        self.assertNotIn('THISISAPROMPTSECRET', json.dumps(self.sent))

    def test_an_upload_the_server_cannot_take_yet_is_retried_then_dropped(self):
        answers = [False, True]
        self.ferry.send = lambda *args: answers.pop(0)
        self.ferry.offer('claude', {'session': SESSION}, [('screenshot', 'u1', self.clock.now, {'data': 'AA=='})])
        entry = self.ferry.queue.get()
        self.assertFalse(self.ferry.deliver(entry))  # the session has not reached the server yet
        self.assertTrue(self.ferry.deliver(entry))
        self.ferry.send = lambda *args: False
        self.clock.now += media.GIVE_UP + 1
        self.assertTrue(self.ferry.deliver(entry))  # given up


if __name__ == '__main__':
    unittest.main()
