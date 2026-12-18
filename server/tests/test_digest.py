"""Digests of what projects received and agents did, against a fake model endpoint."""
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
for project in ('server', 'packages/python/axon_protocol'):
    sys.path.insert(0, str(ROOT/project))
from axon_server import digest
from axon_server.journal import Journal, handler

P1, P2 = '1' * 64, '2' * 64


def says(*bullets, headline='The gist.'):
    return 'Here:\n' + json.dumps({'headline': headline, 'bullets': bullets})


def speaks(*sentences):
    return 'Here:\n' + json.dumps({'sentences': sentences})


class DigestTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.journal = Journal(Path(tmp.name)/'journal.db')
        self.now, self.count, self.requests, self.answers = time.time() - 4000, 0, [], [says('Did a thing')]

        class Model(BaseHTTPRequestHandler):
            def do_POST(handler):
                self.requests.append(json.loads(handler.rfile.read(int(handler.headers['Content-Length']))))
                answer = self.answers[min(len(self.requests), len(self.answers)) - 1]
                code, text = answer if isinstance(answer, tuple) else (200, answer)
                out = json.dumps({'choices': [{'message': {'content': text}}]}).encode()
                handler.send_response(code)
                handler.send_header('Content-Length', str(len(out)))
                handler.end_headers()
                handler.wfile.write(out)

            def log_message(self, *_):
                pass

        self.digests = digest.Digests(self.journal, self.serve(HTTPServer, Model) + '/v1/', 'small', clock=lambda: self.now)

    def serve(self, kind, of):
        server = kind(('127.0.0.1', 0), of)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return 'http://127.0.0.1:%d' % server.server_port

    def event(self, session, kind='progress', at=None, **data):
        self.count += 1
        self.journal.ingest(dict(version=1, source='s', session=session, id=str(self.count), kind=kind,
                                 at=(self.now if at is None else at) + self.count / 1000,
                                 data={'agent': 'claude', 'machine': 'forge', **data}))

    def work(self):
        self.event('a', 'start', project='axon', project_id=P1, goal='Fix the parser')
        self.event('a', 'heartbeat', step='Reading the parser')
        self.event('a', 'heartbeat', step='Reading the parser')
        self.event('a', 'heartbeat', step='Parser fixed, tests pass')
        self.event('b', 'start', agent='hermes', topic='home folder', goal='Tidy the notes')

    def test_projects_and_agents_are_digested_from_titles_and_lines(self):
        self.now = time.time() - 1
        self.work()
        self.assertEqual(self.digests.refresh(), 3)
        about = {body['messages'][0]['content'].count('about one project'): body for body in self.requests}
        self.assertEqual(about[1]['messages'][1]['content'],
                         '## Fix the parser (claude on forge, axon, working)\n- Reading the parser\n- Parser fixed, tests pass')
        self.now += 1
        base = self.serve(ThreadingHTTPServer, handler(self.journal, digests=self.digests))
        with urlopen(base + '/digests') as response:
            view = json.load(response)
        project, = view['projects']
        self.assertEqual((project['id'], project['name'], project['headline'], project['bullets'], project['sessions']),
                         (P1, 'axon', 'The gist', ['Did a thing'], 1))
        self.assertEqual({(a['machine'], a['agent']) for a in view['agents']}, {('forge', 'claude'), ('forge', 'hermes')})
        self.assertNotIn('text', project)

    def test_a_quiet_session_is_summarised_in_sentences_of_its_own(self):
        self.answers = [speaks('Read the parser.', 'Fixed it and the tests pass.')]
        self.work()
        self.now += digest.QUIET + 1
        self.digests.refresh()
        asked = [body for body in self.requests if 'sentences' in body['messages'][0]['content']]
        self.assertEqual(len(asked), 2)  # one request per session
        self.assertNotIn('About:', asked[0]['messages'][0]['content'])
        notes = next(body['messages'][1]['content'] for body in asked if 'Fix the parser' in body['messages'][1]['content'])
        self.assertIn('- Parser fixed, tests pass', notes)
        self.now += 1
        base = self.serve(ThreadingHTTPServer, handler(self.journal, digests=self.digests))
        with urlopen(base + '/digests') as response:
            view = json.load(response)
        written = {row['session']: row for row in view['sessions']}
        self.assertEqual(written['a']['sentences'], ['Read the parser.', 'Fixed it and the tests pass.'])
        self.assertEqual((written['a']['source'], written['a']['agent']), ('s', 'claude'))
        self.assertNotIn('text', written['a'])
        self.assertFalse(written['a']['stale'])
        self.event('a', step='Reopened after a regression')
        self.now += 1
        resumed = {row['session']: row for row in self.digests.view()['sessions']}
        self.assertTrue(resumed['a']['stale'])
        self.assertFalse(resumed['b']['stale'])

    def test_one_useless_answer_costs_one_scope_not_the_pass(self):
        self.answers = [json.dumps({'sentences': ['Fixed the parser.']})]  # no bullets: the project digest cannot use it
        self.work()
        self.now += digest.QUIET + 1
        with self.assertLogs(level='WARNING'):
            self.assertEqual(self.digests.refresh(), 2)  # both sessions still got their sentences
        self.assertEqual(self.digests.view()['projects'], [])

    def test_a_session_still_talking_waits_for_its_sentences(self):
        self.work()
        self.now += 1  # the last line is the newest thing there is
        self.digests.refresh()
        self.assertEqual([key for key in self.digests.stored() if key[0] == 'session'], [])

    def test_a_pass_only_sums_so_many_sessions(self):
        for n in range(digest.PER_PASS + 3):
            self.event('s%d' % n, 'start', project='axon', project_id=P1, goal='Task %d' % n)
        self.now += digest.QUIET + 1
        self.assertEqual(self.digests.refresh(), digest.PER_PASS + 2)  # the project and agent go too, in one shape
        self.assertEqual(self.digests.refresh(), 3)                    # the rest catch up next pass

    def test_what_a_session_left_behind_is_part_of_its_notes(self):
        self.assertEqual(digest.shown({'changes': {'files': 1, 'added': 20, 'removed': 4, 'commits': 1, 'uncommitted': 2}}, 3),
                         '1 file touched (+20 −4), 1 commit, 2 files left uncommitted, 3 pictures shared')
        self.assertEqual(digest.shown({}, None), '')

    def test_rewritten_only_when_changed_and_not_too_often(self):
        self.work()
        self.digests.refresh()
        self.now += digest.EVERY
        self.assertEqual(self.digests.refresh(), 0)
        self.event('a', 'heartbeat', step='Lexer too')
        self.assertEqual(self.digests.refresh(), 2)  # the project, and the agent working on it
        self.event('a', 'heartbeat', step='And the printer')
        self.assertEqual(self.digests.refresh(), 0)
        self.now += digest.EVERY
        # The project and its agent again, and now the other session, which has been quiet long enough.
        self.assertEqual(self.digests.refresh(), 3)

    def test_hidden_and_quiet_projects_drop_out(self):
        self.work()
        self.event('c', 'start', at=self.now - digest.PERIOD - 60, project='old', project_id=P2, goal='Long ago')
        self.event('c', 'heartbeat', liveness='alive')  # still open, but nothing was done
        self.digests.refresh()
        self.assertEqual([p['name'] for p in self.digests.view()['projects']], ['axon'])
        self.journal.update_project(P1, {'hidden': True})
        self.assertEqual(self.digests.view()['projects'], [])  # at once, not at the next rewrite
        self.assertNotIn('Fix the parser', json.dumps(self.digests.view()))
        self.digests.refresh()
        self.assertEqual({key for key in self.digests.stored()}, {('agent', 'forge/hermes')})

    def test_a_failure_keeps_the_old_digest_and_waits(self):
        self.work()
        self.digests.refresh()
        self.answers = [(500, '')]
        self.now += digest.EVERY
        self.event('a', 'heartbeat', step='More')
        asked = len(self.requests)
        with self.assertLogs(level='WARNING'):
            self.assertEqual(self.digests.refresh(), 0)
        self.assertEqual(self.digests.refresh(), 0)
        self.assertEqual(len(self.requests), asked + 1)
        self.assertEqual(self.digests.view()['projects'][0]['bullets'], ['Did a thing'])
        self.answers = [says('Recovered')]
        self.now += digest.RETRY
        self.assertEqual(self.digests.refresh(), 2)

    def test_off_without_a_model(self):
        self.work()
        off = digest.Digests(self.journal)
        self.assertEqual(off.refresh(), 0)
        self.assertEqual(off.view(), {'version': 1, 'enabled': False, 'period_seconds': digest.PERIOD,
                                      'projects': [], 'agents': [], 'sessions': []})

    def test_answers_are_bounded(self):
        found = digest.parse('<think>{no}</think>' + says(*['- word ' * 100] * 9, 7, headline=None))
        self.assertEqual((found['headline'], len(found['bullets'])), ('', digest.BULLETS))
        self.assertLessEqual(max(map(len, found['bullets'])), digest.BULLET)
        for bad in ('', 'no json', '{"bullets": "x"}', '{"bullets": []}'):
            with self.assertRaises(ValueError):
                digest.parse(bad)

    def test_sentences_are_bounded(self):
        found = digest.parse_sentences('<think>{no}</think>' + json.dumps({'sentences': [str(n) + ' word' * 100 for n in range(6)]}))
        self.assertEqual(len(found['sentences']), digest.SENTENCES)
        self.assertLessEqual(max(map(len, found['sentences'])), digest.SENTENCE + 1)
        self.assertTrue(all(s.endswith(('.', '…')) for s in found['sentences']))
        # A model that answers in the other shape about the same notes is not thrown away.
        self.assertEqual(digest.parse_sentences(says('Did a thing'))['sentences'], ['The gist.', 'Did a thing.'])
        self.assertEqual(digest.parse_sentences(speaks('Fixed it.', 'fixed it', 'Ship now?', 'Extra'))['sentences'],
                         ['Fixed it.', 'Ship now?'])
        for bad in ('{"bullets": 3}', '{"bullets": "oops"}', '', 'no json', '{"sentences": "x"}', '{"sentences": []}'):
            with self.assertRaises(ValueError):
                digest.parse_sentences(bad)

    def test_material_is_bounded_and_keeps_the_newest(self):
        for n in range(60):
            self.event('s%d' % n, 'start', project='axon', project_id=P1, goal='Task %d ' % n + 'x' * 300)
        text = digest.material(self.journal, self.now + 1)['project', P1]['text']
        self.assertLess(len(text), digest.MATERIAL + 200)
        self.assertIn('Task 59 ', text)
        self.assertNotIn('Task 0 ', text)


if __name__ == '__main__':
    unittest.main()
