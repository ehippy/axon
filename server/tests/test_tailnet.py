import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'server'), str(ROOT/'packages/python/axon_protocol')]
from axon_server.journal import Journal, handler
from axon_server.tailnet import FRESH, Tailnet


def node(name, online, **more):
    return {'DNSName': name+'.example.ts.net.', 'HostName': 'localhost', 'OS': 'linux', 'Online': online,
            'LastSeen': '0001-01-01T00:00:00Z', 'TailscaleIPs': ['SECRET-ADDRESS'], 'PublicKey': 'SECRET-KEY', **more}


STATUS = {'BackendState': 'Running', 'Self': node('server', True), 'Peer': {
    'a': node('phone', True, OS='iOS'), 'b': node('laptop', False, LastSeen='2026-01-02T03:04:05.1Z'),
    'c': {**node('x', True), 'DNSName': 'se-got-wg-001.mullvad.ts.net.'}, 'd': {'HostName': 'nameless'}}}


class TailnetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.now = Path(tmp.name), 100.0
        self.command = self.root/'tailscale'
        self.says(STATUS)
        self.tailnet = Tailnet(str(self.command), clock=lambda: self.now)

    def says(self, status, code=0):
        (self.root/'status.json').write_text(json.dumps(status))
        self.command.write_text('#!/bin/sh\ncat "%s"\nexit %d\n' % (self.root/'status.json', code))
        self.command.chmod(0o755)

    def serve(self, **options):
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(Journal(self.root/'journal.db'), **options))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return 'http://127.0.0.1:%d/tailnet' % server.server_port

    def test_lists_names_and_state_and_nothing_private(self):
        with urlopen(self.serve(tailnet=self.tailnet)) as response:
            body = response.read().decode()
        self.assertNotIn('SECRET', body)
        found = json.loads(body)['devices']
        self.assertEqual([(d['name'], d['os'], d['online']) for d in found],
                         [('laptop', 'linux', False), ('phone', 'iOS', True), ('server', 'linux', True)])
        self.assertAlmostEqual(found[0]['last_seen'], 1767323045.1, places=1)
        self.assertIsNone(found[1]['last_seen'])

    def test_is_off_unless_enabled_and_says_when_tailscale_cannot_answer(self):
        with self.assertRaises(HTTPError) as off:
            urlopen(self.serve())
        self.assertEqual(off.exception.code, 404)
        off.exception.close()
        for status, code in (({'BackendState': 'Stopped'}, 0), (STATUS, 1), ([], 0)):
            self.says(status, code)
            self.assertIsNone(Tailnet(str(self.command)).view())
        with self.assertRaises(HTTPError) as gone:
            urlopen(self.serve(tailnet=Tailnet(str(self.root/'missing'))))
        self.assertEqual(gone.exception.code, 503)
        gone.exception.close()

    def test_one_answer_serves_many_readers_briefly(self):
        self.assertEqual(len(self.tailnet.view()), 3)
        self.says({**STATUS, 'Peer': {}})
        self.assertEqual(len(self.tailnet.view()), 3)
        self.now += FRESH
        self.assertEqual(len(self.tailnet.view()), 1)


if __name__ == '__main__':
    unittest.main()
