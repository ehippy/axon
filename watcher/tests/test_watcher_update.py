"""The watcher following the server's deployed commit, against a real origin and clone."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
for package in ('watcher', 'runner', 'packages/python/axon_reporter', 'packages/python/axon_protocol'):
    sys.path.insert(0, str(ROOT / package))
from axon_watcher import update


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.origin, self.clone = Path(tmp.name) / 'origin', Path(tmp.name) / 'clone'
        for key, value in (('AXON_WATCH_UPDATE', '1'), ('AXON_CONFIG_FILE', str(Path(tmp.name) / 'none'))):
            self.addCleanup(lambda k=key, v=os.environ.get(key): os.environ.pop(k, None) if v is None else os.environ.update({k: v}))
            os.environ[key] = value
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(self.origin)], check=True)
        self.old = self.commit('watcher/code.py', 'one')
        subprocess.run(['git', 'clone', '-q', str(self.origin), str(self.clone)], check=True)
        self.now, self.target, self.good, self.said = 0, None, True, []
        self.updater = update.Updater(lambda *w: self.said.append(' '.join(map(str, w))), self.clone, lambda: self.now,
                                      lambda: self.target, lambda root: self.good)

    def git(self, where, *words):
        return subprocess.run(['git', '-C', str(where), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', *words],
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, name, text):
        path = self.origin / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        self.git(self.origin, 'add', '.')
        self.git(self.origin, 'commit', '-q', '-m', text)
        return self.git(self.origin, 'rev-parse', 'HEAD')

    def due(self):
        self.now += update.EVERY
        return self.updater.due(), self.git(self.clone, 'rev-parse', 'HEAD')

    def test_takes_the_deployed_commit_and_not_a_newer_one(self):
        self.target = self.commit('watcher/code.py', 'two')
        self.commit('watcher/code.py', 'not through CI yet')
        self.assertFalse(self.updater.due())  # not yet time
        self.assertEqual(self.due(), (True, self.target))
        self.assertEqual(self.due(), (False, self.target))

    def test_off_unless_asked_for(self):
        self.target = self.commit('watcher/code.py', 'two')
        os.environ['AXON_WATCH_UPDATE'] = '0'
        self.assertEqual(self.due(), (False, self.old))

    def test_a_version_that_fails_its_check_is_taken_back_and_not_retried(self):
        self.target, self.good = self.commit('watcher/code.py', 'broken'), False
        self.assertEqual(self.due(), (False, self.old))
        self.assertEqual((self.clone / 'watcher/code.py').read_text(), 'one')
        self.good = True
        self.assertEqual(self.due(), (False, self.old))
        self.target = self.commit('watcher/code.py', 'mended')
        self.assertEqual(self.due(), (True, self.target))

    def test_no_restart_for_changes_elsewhere(self):
        self.target = self.commit('server/code.py', 'two')
        self.assertEqual(self.due(), (False, self.target))

    def test_never_backwards_off_main_or_over_local_changes(self):
        new = self.target = self.commit('watcher/code.py', 'two')
        self.due()
        self.target = self.old
        self.assertEqual(self.due(), (False, new))
        self.git(self.origin, 'checkout', '-q', '-b', 'side')
        self.target = self.commit('watcher/code.py', 'side')
        self.assertEqual(self.due(), (False, new))
        self.assertIn('not on main', self.said[-1])
        self.git(self.origin, 'checkout', '-q', 'main')
        self.target = self.commit('watcher/code.py', 'three')
        (self.clone / 'watcher/code.py').write_text('mine')
        self.assertEqual(self.due(), (False, new))
        self.assertEqual((self.clone / 'watcher/code.py').read_text(), 'mine')
        said = len(self.said)
        self.due()
        self.assertEqual(len(self.said), said)  # said once

    def test_this_version_passes_its_own_check(self):
        with tempfile.TemporaryDirectory() as home:
            for key in ('HOME', 'CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'HERMES_HOME', 'XDG_DATA_HOME', 'PI_CODING_AGENT_DIR'):
                self.addCleanup(lambda k=key, v=os.environ.get(key): os.environ.pop(k, None) if v is None else os.environ.update({k: v}))
                os.environ[key] = home
            self.assertTrue(update.works(ROOT))
            self.assertFalse(update.works(Path(home)))


if __name__ == '__main__':
    unittest.main()
