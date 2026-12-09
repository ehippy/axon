"""Questions raised on a mirror and a phone, once each, and taken down when answered."""
from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
for path in ('packages/python/axon_protocol', 'server'):
    sys.path.insert(0, str(ROOT / path))
from axon_server.journal import Journal
from axon_server.notify import Notifier, targets


class NotifyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.journal = Journal(Path(tmp.name) / 'j.sqlite3')
        self.sent, self.down, self.count, self.now = [], set(), 0, time.time()
        self.notifier = self.make()

    def make(self):
        return Notifier(self.journal, targets(['mirror=http://mirror.example:8000', 'ntfy=https://push.example/axon']), 120,
                        'http://axon.example', lambda: self.now, self.request)

    def request(self, method, url, payload, token):
        if url.split('/')[2] in self.down:
            raise OSError('unreachable')
        self.sent.append((method, url, payload))

    def tell(self, kind, **data):
        self.count += 1
        self.journal.ingest({'version': 1, 'source': 'claude-a', 'session': 'one', 'id': str(self.count), 'kind': kind,
                             'at': time.time() - 5 + self.count / 1000, 'data': {'agent': 'claude', 'machine': 'studio', 'project': 'tide', 'goal': 'Sync', **data}})

    def passes(self, seconds):
        self.now += seconds
        self.notifier.once()
        sent, self.sent = self.sent, []
        return sent

    def test_a_question_is_raised_once_after_a_wait_and_taken_down_when_answered(self):
        self.tell('start', state='working')
        self.assertEqual(self.passes(0), [])
        self.tell('waiting', state='waiting', step='Keep both files?', needs_you=True)
        self.assertEqual(self.passes(0), [])
        self.assertEqual(self.passes(60), [])
        mirror, phone = self.passes(60)
        self.assertEqual(mirror[:2], ('POST', 'http://mirror.example:8000/api/notify'))
        self.assertEqual((mirror[2]['title'], mirror[2]['body'], mirror[2]['level']), ('Claude needs you: tide', 'Keep both files?\nSync, on studio', 'notice'))
        self.assertEqual((phone[1], phone[2]['topic']), ('https://push.example', 'axon'))
        self.assertIn('session=one', phone[2]['click'])
        self.notifier = self.make()  # a restart repeats nothing
        self.assertEqual(self.passes(600), [])
        self.tell('progress', state='working', user_turn=True)
        self.assertEqual(self.passes(5), [('DELETE', 'http://mirror.example:8000/api/notify', {'which': mirror[2]['key']})])
        self.assertEqual(self.passes(5), [])

    def test_one_answered_quickly_stays_quiet(self):
        self.tell('waiting', state='waiting', step='Go on?', needs_you=True)
        self.passes(0)
        self.tell('progress', state='working', user_turn=True)
        self.assertEqual(self.passes(300), [])

    def test_an_unreachable_target_is_retried_without_holding_up_the_other(self):
        self.down.add('mirror.example:8000')
        self.tell('waiting', state='waiting', step='Go on?', needs_you=True)
        self.passes(0)
        with self.assertLogs(level='WARNING'):
            self.assertEqual([s[1] for s in self.passes(120)], ['https://push.example'])
        self.down.clear()
        self.assertEqual(self.passes(5), [])
        self.assertEqual([s[1] for s in self.passes(60)], ['http://mirror.example:8000/api/notify'])

    def test_options(self):
        self.assertEqual(targets(['mirror=http://m:1/'], ['mirror=~/t']), [('mirror', 'http://m:1', '~/t')])
        for bad in ('mail=http://m', 'mirror=m', 'ntfy=https://push.example', 'ntfy=https://push.example/a/b'):
            with self.assertRaises(ValueError):
                targets([bad])


if __name__ == '__main__':
    unittest.main()
