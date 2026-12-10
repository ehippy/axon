import base64
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
for package in ('server', 'packages/python/axon_protocol'):
    sys.path.insert(0, str(ROOT / package))
from axon_server.journal import Journal, handler, media_type

PNG = b'\x89PNG\r\n\x1a\n' + b'\0' * 64
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


def item(ident='m1', data=PNG, at=None, **fields):
    return {'id': ident, 'at': time.time() if at is None else at, 'kind': 'screenshot',
            'data': base64.b64encode(data).decode(), **fields}


class MediaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'journal.db'
        self.journal = Journal(self.db)
        self.journal.ingest(dict(version=1, source='test', session='s', id='start', at=time.time(), kind='start',
                                 data={'agent': 'claude', 'machine': 'host-a'}))
        self.credential = self.journal.mint_host_credential('host-a')['credential']
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), handler(self.journal, token='t' * 20))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def post(self, body, credential=None):
        request = Request(self.base + '/sessions/test/s/media', data=json.dumps(body).encode(),
                          headers={'Content-Type': 'application/json', **({'Authorization': 'Bearer ' + credential} if credential else {})})
        with urlopen(request) as response:
            return json.load(response)

    def get(self, path):
        with urlopen(self.base + path) as response:
            return response.read(), response.headers

    def test_only_the_owning_host_can_add_media(self):
        for credential in (None, 'wrong', self.journal.mint_host_credential('host-b')['credential']):
            with self.assertRaises(HTTPError) as caught:
                self.post(item(), credential)
            self.assertEqual(caught.exception.code, 401)
        added = self.post(item(caption='the login page', name='shot.png', kind='shared'), self.credential)
        self.assertEqual(added['added'], 1)
        self.assertEqual(self.post(item(), self.credential), {'added': 0})  # resent: ignored
        listed = json.loads(self.get('/sessions/test/s/media')[0])['media']
        self.assertEqual([(m['kind'], m['caption'], m['mime'], m['url']) for m in listed],
                         [('shared', 'the login page', 'image/png', added['url'])])
        body, headers = self.get(added['url'])
        self.assertEqual(body, PNG)
        self.assertEqual(headers['Content-Type'], 'image/png')
        self.assertIn('immutable', headers['Cache-Control'])
        self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')

    def test_the_board_and_gallery_see_the_newest(self):
        now = time.time()
        self.post(item('a', at=now - 60), self.credential)
        self.post(item('b', PNG + b'x', at=now), self.credential)
        row = json.loads(self.get('/sessions')[0])['sessions'][0]
        self.assertEqual((row['media']['count'], row['media']['latest']['id']), (2, 'b'))
        self.assertEqual([m['id'] for m in row['media']['recent']], ['b', 'a'])  # newest first, for the card's row
        gallery = json.loads(self.get('/media?since=%d' % (now - 30))[0])['media']
        self.assertEqual([m['id'] for m in gallery], ['b'])
        for n in range(8):
            self.post(item('c%d' % n, PNG + bytes([n]), at=now + n), self.credential)
        row = json.loads(self.get('/sessions')[0])['sessions'][0]
        self.assertEqual(row['media']['count'], 10)
        self.assertEqual([m['id'] for m in row['media']['recent']], ['c7', 'c6', 'c5', 'c4', 'c3', 'c2'])

    def test_the_server_believes_the_bytes_not_the_host(self):
        for bad in (item(data=b'#!/bin/sh\nrm -rf /\n'), item(data=b'<html><script>1</script></html>'),
                    item(kind='prompt'), item(ident='../x'), {**item(), 'data': 'not base64!'},
                    item(data=b'\x89PNG\r\n\x1a\n' + b'\0' * (8 << 20)), item(name='../../etc/passwd')):
            with self.assertRaises(HTTPError) as caught:
                self.post(bad, self.credential)
            self.assertEqual(caught.exception.code, 400, bad.get('kind'))
        self.assertEqual(media_type(b'%PDF-1.7'), 'application/pdf')
        self.assertEqual(media_type(b'\0\0\0\x18ftypmp42'), 'video/mp4')

    def test_an_svg_cannot_script_the_dashboard(self):
        url = self.post(item(data=SVG), self.credential)['url']
        _, headers = self.get(url)
        self.assertEqual(headers['Content-Type'], 'image/svg+xml')
        self.assertIn('sandbox', headers.get_all('Content-Security-Policy'))
        with self.assertRaises(HTTPError) as caught:
            self.get('/media/' + '0' * 64)
        self.assertEqual(caught.exception.code, 404)
        with self.assertRaises(HTTPError):
            self.get('/media/..%2Fjournal.db')

    def test_media_expires_and_files_go_with_it(self):
        now = time.time()
        old = self.journal.add_media('test', 's', self.credential, item('old', PNG + b'old', at=now - 8 * 86400))
        self.journal.add_media('test', 's', self.credential, item('new', at=now))
        self.journal.prune(now)
        self.assertEqual([m['id'] for m in self.journal.media('test', 's')], ['new'])
        self.assertFalse(self.journal.media_path(old['url'].rsplit('/', 1)[1]).exists())

    def test_the_oldest_go_when_the_budget_is_spent(self):
        journal = Journal(self.db, media_bytes=8 << 20)
        big = b'\x89PNG\r\n\x1a\n' + b'\0' * (3 << 20)
        for i in range(4):
            journal.add_media('test', 's', self.credential, item(str(i), big + bytes([i]), at=time.time() + i))
        self.assertEqual([m['id'] for m in journal.media('test', 's')], ['3', '2'])
        self.assertEqual(len(list(journal.media_dir.glob('*/*'))), 2)


if __name__ == '__main__':
    unittest.main()
