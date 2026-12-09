"""Follow the commit the Axon server has deployed, which has passed CI. Off unless AXON_WATCH_UPDATE=1.

The server only names a commit. The code comes from this checkout's own origin, and a commit is taken
only if it is on origin's main and ahead of what runs here, so a server cannot point a host at
anything else. The new version must get through one real pass, reporting nothing, or the checkout
goes back to the old one.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

from axon_reporter.report import setting

ROOT = Path(__file__).resolve().parents[2]
EVERY = 600
USED = ('watcher', 'packages/python', 'runner')  # what a running watcher is made of


def enabled():
    return setting('AXON_WATCH_UPDATE', '0').strip().lower() in ('1', 'true', 'yes', 'on')


def deployed():
    """The commit the server runs, or None if it does not say."""
    url = (setting('AXON_SERVER') or 'http://%s:8510' % setting('AXON_BROKER', 'localhost')).rstrip('/')
    with urllib.request.urlopen(url + '/update', timeout=3) as response:
        commit = json.load(response).get('commit')
    return commit if isinstance(commit, str) and re.fullmatch(r'[0-9a-f]{40}', commit) else None


def works(root):
    """One pass of the version in this checkout over the real transcripts, with its own state and nowhere to send."""
    with tempfile.TemporaryDirectory() as home:
        env = {**os.environ, 'AXON_ACTIVITY_HOME': home, 'AXON_MOSQUITTO_PUB': os.path.join(home, 'none'),
               'AXON_SUMMARY_URL': '', 'AXON_TRANSCRIPT': '', 'AXON_MEDIA': ''}
        try:
            return subprocess.run([sys.executable, str(root / 'watcher/axon-watch'), 'once'], env=env, timeout=120,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        except subprocess.TimeoutExpired:
            return False


class Updater:
    def __init__(self, log, root=ROOT, clock=time.time, deployed=deployed, works=works):
        self.log, self.root, self.clock, self.deployed, self.works = log, Path(root), clock, deployed, works
        self.checked, self.refused, self.complaint = clock(), None, None

    def git(self, *words):
        done = subprocess.run(['git', '-C', str(self.root), *words], capture_output=True, text=True, timeout=60,
                              stdin=subprocess.DEVNULL, env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
        if done.returncode:
            raise RuntimeError('git %s: %s' % (words[0], (done.stderr.strip().splitlines() or ['failed'])[-1]))
        return done.stdout.strip()

    def contains(self, branch, commit):
        return subprocess.run(['git', '-C', str(self.root), 'merge-base', '--is-ancestor', commit, branch],
                              capture_output=True, timeout=60).returncode == 0

    def due(self):
        """Update if it is time to; True when the caller should restart into the new version."""
        if not enabled() or self.clock() - self.checked < EVERY:
            return False
        self.checked = self.clock()
        try:
            restart = self.update()
            self.complaint = None
            return restart
        except Exception as error:  # offline, no git, a checkout someone works in: stay on this version, say it once
            if str(error) != self.complaint:
                self.complaint = str(error)
                self.log('update skipped:', error)
            return False

    def update(self):
        commit, old = self.deployed(), self.git('rev-parse', 'HEAD')
        if not commit or commit in (old, self.refused) or self.contains('HEAD', commit):
            return False
        if self.git('status', '--porcelain', '--untracked-files=no'):
            raise RuntimeError('the checkout has local changes')
        self.git('fetch', '-q', 'origin', '+refs/heads/main:refs/remotes/origin/main')
        if not self.contains('refs/remotes/origin/main', commit):
            raise RuntimeError('the deployed commit is not on main')
        self.git('merge', '-q', '--ff-only', commit)
        if not self.git('diff', '--name-only', old, commit, '--', *USED):
            return False
        if not self.works(self.root):
            self.git('reset', '-q', '--keep', old)
            self.refused = commit
            self.log('update to', commit[:7], 'failed its check; staying on', old[:7])
            return False
        self.log('updated', old[:7], 'to', commit[:7])
        return True
