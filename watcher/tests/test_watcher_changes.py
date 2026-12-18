import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
for package in ('watcher', 'runner', 'packages/python/axon_reporter', 'packages/python/axon_protocol'):
    sys.path.insert(0, str(ROOT / package))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from axon_protocol import validate
from axon_watcher import changes
import test_watcher as shared


def borrowed(*names):
    """The watcher tests' fixture, without running those tests again here."""
    return {n: shared.WatcherTests.__dict__[n] for n in names}


class ChangeTests(unittest.TestCase):
    """What a session changed in its checkout, counted at each turn's end."""
    locals().update(borrowed('restore', 'watcher', 'events', 'claude_file', 'claude', 'prompt', 'tool_use',
                             'reply', 'append'))

    def setUp(self):
        shared.WatcherTests.setUp(self)
        # The checkout's first commit is long before any session here, in its reflog too.
        subprocess.run(['git', '-C', str(self.project), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                        'commit', '-q', '--amend', '--allow-empty', '-m', 'root'], check=True,
                       env={**os.environ, 'GIT_COMMITTER_DATE': '@946684800 +0000'})

    def git(self, *args, folder=None, at=None):
        subprocess.run(['git', '-C', str(folder or self.project), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                        *args], check=True, capture_output=True,
                       env={**os.environ, **({'GIT_COMMITTER_DATE': '@%d +0000' % at} if at else {})})

    def write(self, name, text, folder=None):
        path = (folder or self.project) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def turn(self, watcher, path):
        """One turn: a prompt, a tool, then the reply that ends it."""
        self.clock.now += 5
        self.append(path, self.prompt('go'), self.tool_use('Edit'))
        watcher.once()
        self.clock.now += 5
        self.append(path, self.reply())
        watcher.once()
        return [e['data'].get('changes') for e in self.events() if e['kind'] == 'waiting'][-1]

    def test_counts_commits_and_uncommitted_work_without_paths(self):
        watcher, path = self.watcher(), self.claude_file()
        self.write('old.py', 'kept\n' * 10)
        self.git('add', '.'); self.git('commit', '-qm', 'before the session', at=946684900)
        self.clock.now = time.time() - 60  # the session began a minute ago
        self.assertEqual(self.turn(watcher, path), {'added': 0, 'removed': 0, 'files': 0, 'commits': 0,
                                                    'uncommitted': 0, 'languages': {}})
        self.write('secret_name.py', 'a\nb\nc\n')
        self.write('package-lock.json', '{}\n' * 500)                 # a lockfile: no lines
        self.write('gen/out.js', 'x\n' * 40)
        self.write('.gitattributes', 'gen/** linguist-generated\n')  # marked generated: no lines
        self.git('add', '.'); self.git('commit', '-qm', 'in the session')
        self.write('old.py', 'kept\n' * 8 + 'new\n')                  # uncommitted: +1 -2
        self.write('notes.md', 'one\ntwo')                            # untracked, no final newline
        got = self.turn(watcher, path)
        self.assertEqual(got, {'added': 3 + 1 + 1 + 2, 'removed': 2, 'files': 4, 'commits': 1, 'uncommitted': 2,
                               'languages': {'Python': 6, 'Markdown': 2, 'Other': 1}})
        validate({'version': 1, 'source': 's', 'session': 's', 'id': 'i', 'kind': 'waiting', 'at': 1,
                  'data': {'changes': got}})
        sent = json.dumps(self.events())
        for private in ('secret_name', 'old.py', 'notes', 'package-lock', str(self.project)):
            self.assertNotIn(private, sent)

    def test_pulled_work_is_not_counted_but_merged_away_work_is(self):
        watcher, path = self.watcher(), self.claude_file()
        self.clock.now = time.time() - 60  # the session began a minute ago
        self.turn(watcher, path)
        other = self.root / 'other'
        self.git('clone', '-q', str(self.project), str(other), folder=self.root)
        self.write('theirs.rs', 'fn a() {}\n' * 20, folder=other)
        self.git('add', '.', folder=other); self.git('commit', '-qm', 'someone else', folder=other)
        self.git('pull', '-q', '--ff-only', str(other), 'dev')           # pulled: not this session's work
        self.git('switch', '-qc', 'feature')
        self.write('mine.go', 'package a\n' * 4)
        self.git('add', '.'); self.git('commit', '-qm', 'mine')
        self.git('switch', '-q', 'dev')                                  # its branch is no longer checked out
        self.git('branch', '-qD', 'feature')
        got = self.turn(watcher, path)
        self.assertEqual((got['commits'], got['added'], got['languages']), (1, 4, {'Go': 4}))

    def test_sessions_in_one_checkout_are_marked_shared(self):
        watcher, path = self.watcher(), self.claude_file()
        self.clock.now = time.time() - 60  # the session began a minute ago
        self.turn(watcher, path)
        self.assertNotIn('shared', self.turn(watcher, path))
        twin = path.with_name('22222222-2222-3333-4444-555555555555.jsonl')
        line = self.prompt('go').replace(shared.CLAUDE_ID, twin.stem)
        self.append(twin, line)
        watcher.once()
        self.assertTrue(self.turn(watcher, path)['shared'])

    def test_can_be_turned_off(self):
        os.environ['AXON_WATCH_CHANGES'] = '0'
        self.addCleanup(os.environ.pop, 'AXON_WATCH_CHANGES', None)
        self.clock.now = time.time() - 60  # the session began a minute ago
        self.assertIsNone(self.turn(self.watcher(), self.claude_file()))

    def test_outside_git_nothing_is_counted(self):
        folder = self.root / 'notes'
        folder.mkdir()
        watcher, path = self.watcher(), self.claude_file()
        self.clock.now = time.time() - 60  # the session began a minute ago
        original = self.prompt
        self.prompt = lambda text, at=None: original(text, at).replace(str(self.project), str(folder))
        self.reply_ = self.reply
        self.reply = lambda at=None: self.reply_(at).replace(str(self.project), str(folder))
        self.assertIsNone(self.turn(watcher, path))
        self.assertIsNone(self.turn(watcher, path))

    def test_languages(self):
        self.assertEqual([changes.language(p) for p in ('a/b.PY', 'Dockerfile', 'x.tsx', 'README', 'c.h')],
                         ['Python', 'Docker', 'TypeScript', 'Other', 'C'])
        for name in {*changes.SUFFIXES.values(), *changes.NAMES.values(), 'Other'}:  # every name the protocol accepts
            validate({'version': 1, 'source': 's', 'session': 's', 'id': 'i', 'kind': 'waiting', 'at': 1, 'data': {
                'changes': {'added': 1, 'removed': 0, 'files': 1, 'commits': 0, 'uncommitted': 0, 'languages': {name: 1}}}})


class ChangeContractTests(unittest.TestCase):
    def event(self, value):
        return {'version': 1, 'source': 's', 'session': 's', 'id': 'i', 'kind': 'waiting', 'at': 1, 'data': {'changes': value}}

    def test_only_counts_and_language_names_are_accepted(self):
        good = {'added': 1, 'removed': 2, 'files': 1, 'commits': 0, 'uncommitted': 1, 'languages': {'C++': 3}, 'shared': True}
        validate(self.event(good))
        for bad in ({**good, 'added': -1}, {**good, 'files': 1.5}, {**good, 'paths': ['a.py']}, {'added': 1},
                    {**good, 'languages': {'src/secret.py': 1}}, {**good, 'languages': {f'L{i}': 1 for i in range(9)}},
                    {**good, 'shared': 'yes'}, {**good, 'commits': True}, []):
            with self.assertRaises(ValueError, msg=bad):
                validate(self.event(bad))

    def test_the_server_keeps_the_latest_counts_on_the_session(self):
        import tempfile
        sys.path.insert(0, str(ROOT / 'server'))
        from axon_server.journal import Journal
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / 'j.db')
            first = {'added': 1, 'removed': 0, 'files': 1, 'commits': 0, 'uncommitted': 1, 'languages': {'Go': 1}}
            later = {**first, 'added': 9, 'commits': 1}
            for n, counts in enumerate((first, later)):
                journal.ingest({**self.event(counts), 'id': 'e%d' % n, 'at': time.time() - 10 + n})
            self.assertEqual(journal.sessions()[0]['changes'], later)


if __name__ == '__main__':
    unittest.main()
