"""Follow agent transcripts on this host and report their lifecycle to Axon.

Nothing is installed into any agent: no hooks, skills, settings or context. Agents write
their transcripts as they always do; this process reads them from outside and publishes
through the same reporter, outbox and identity the plugin hooks used, so the journal,
dashboard and handset see the same sessions.
"""
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time

from axon_reporter import report, tokens, transcript
from . import changes, databases, media, reply, sources, summary, update

STALE = 900          # a line older than the default lease is history, not activity
HEARTBEAT = 30       # tool activity: at most one heartbeat per session this often
LIVENESS_EVERY = 60  # how often open/closed is checked for recent sessions
TITLES_EVERY = 10    # how often titles kept outside the transcript are looked up
KEEPALIVE = 1200     # an idle but open session renews a one-hour lease this often
RECENT = 86400       # sessions quiet for longer than this are no longer checked
SUMMARY_FIRST = 20   # a new turn is summarized once it has run this long, or when it ends
SUMMARY_EVERY = 120  # and again this often while it goes on
SUMMARY_RETRY = 60   # after a failed request, leave the endpoint alone this long
SHARED_WITHIN = 1800 # another session active in the same checkout this recently shares its changes
PLUGIN_MARK = '/.local/share/axon/plugins/'


def log(*words):
    print(time.strftime('%Y-%m-%dT%H:%M:%S'), *words, file=sys.stderr, flush=True)


def enabled_agents():
    names = report.setting('AXON_WATCH_AGENTS', 'claude,codex,hermes,opencode,pi')
    return [n for n in (w.strip() for w in names.replace(' ', ',').split(','))
            if n in sources.SOURCES or n in databases.DATABASES]


def plugin_hooks_present():
    """Agents that still run Axon plugin hooks; running both would report every session twice."""
    found = []
    for agent, path in (('claude', sources.claude_home() / 'settings.json'),
                        ('codex', sources.codex_home() / 'hooks.json')):
        try:
            if PLUGIN_MARK in path.read_text():
                found.append(agent)
        except OSError:
            pass
    return found


def claude_open_sessions():
    """Session ids `claude agents --json` lists, or None when the listing is unavailable."""
    binary = report.setting('AXON_CLAUDE_BIN') or shutil.which('claude')
    if not binary:
        return None
    try:
        done = subprocess.run([binary, 'agents', '--json'], capture_output=True, text=True, timeout=15,
                              stdin=subprocess.DEVNULL)
        listing = json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    entries = listing.get('agents') if isinstance(listing, dict) else listing
    if not isinstance(entries, list):
        return None
    return {e.get('sessionId') for e in entries if isinstance(e, dict)}


def codex_open(thread):
    """True while a Codex client holds the thread's writer lock (it flocks it while loaded)."""
    try:
        fd = os.open(sources.codex_home() / 'thread-writer-locks' / (thread + '.lock'), os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        return False
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


class Watcher:
    def __init__(self, agents=None, clock=time.time, claude_listing=claude_open_sessions, codex_check=codex_open,
                 summarizer=None, ferry=None):
        self.agents = agents if agents is not None else enabled_agents()
        self.clock, self.claude_listing, self.codex_check = clock, claude_listing, codex_check
        self.path = report.spool_path().with_name('watcher.sqlite3')
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, agent TEXT, offset INTEGER, state TEXT)')
            self.files = {row[0]: {'agent': row[1], 'offset': row[2], 'state': json.loads(row[3])}
                          for row in db.execute('SELECT path, agent, offset, state FROM files')}
        self.beats = {}
        self.checked = self.titled = 0.0
        self.app_titles = sources.AppTitles()
        self.stamps, self.complaints = {}, {}
        self.summarizer = summarizer or summary.Summarizer.configured()
        self.count_changes = changes.enabled()
        self.summarizing, self.summary_pause = set(), 0.0
        self.ferry = ferry if ferry is not None else media.Ferry.configured(log, clock=clock)
        self.found = []  # media the file being read holds, for the ferry

    # -- files -------------------------------------------------------------------------

    def save(self, path, record):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT OR REPLACE INTO files VALUES(?,?,?,?)',
                       (path, record['agent'], record['offset'], json.dumps(record['state'])))

    def forget(self, paths):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany('DELETE FROM files WHERE path=?', [(p,) for p in paths])
        for p in paths:
            self.files.pop(p, None)

    def discover(self, source, path, size, mtime):
        """A file first seen while quiet starts at its end; one still being written is read whole,
        and the staleness check keeps its older lines out of the journal."""
        state = {'session': source.session_from_path(path)}
        record = {'agent': source.agent, 'offset': 0, 'state': state}
        if self.clock() - mtime > STALE:
            record['offset'] = size
            self.prime(source, path, state)
        else:
            state['from_start'] = True
        return record

    def prime(self, source, path, state):
        """Pick up identity and folder from the head of a file we skip into, without reporting."""
        try:
            with open(path, 'rb') as handle:
                for raw in handle.readlines(1 << 20)[:50]:
                    try:
                        line = json.loads(raw)
                    except ValueError:
                        continue
                    if isinstance(line, dict):
                        source.parse(line, state)
                    if state.get('cwd'):
                        break
        except OSError:
            pass
        state.pop('turn', None)
        state['started'] = True

    def read(self, source, path, record):
        signals = []
        with open(path, 'rb') as handle:
            handle.seek(record['offset'])
            for raw in handle:
                if not raw.endswith(b'\n'):
                    break  # still being written; read it next pass
                record['offset'] += len(raw)
                try:
                    line = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(line, dict):
                    signals.extend(source.parse(line, record['state']))
                    if self.ferry and source.agent == 'claude' and (b'"image"' in raw or b'SendUserFile' in raw):
                        self.found.extend(media.claude(line, record['state'], record['state'].get('last_at')))
        return signals

    # -- reporting -----------------------------------------------------------------------

    def emit(self, agent, path, state, signals):
        now = self.clock()
        sent = 0
        session = state.get('session')
        if not session:
            return 0
        for kind, patch, at in signals:
            if at is not None and now - at > STALE:
                continue
            at = min(at or now, now)
            if kind == 'heartbeat':
                if now - self.beats.get((agent, session), 0) < HEARTBEAT:
                    continue
                self.beats[(agent, session)] = now
            if self.count_changes and state.get('cwd') and 'git' not in state:
                try:  # counting starts when a session is first seen, not at its first turn's end
                    state['git'] = changes.baseline(state['cwd'], at) or {'root': None}
                except Exception:
                    state['git'] = {'root': None}
            patch = self.placed(state, patch)
            if kind == 'waiting' and (counted := self.changed(state, now)):
                patch['changes'] = counted
            if kind in ('waiting', 'heartbeat'):
                try:
                    counts = (tokens.session_tokens(agent, session, str(path)) if agent in ('claude', 'codex')
                              else state.get('tokens'))
                    if counts and any(counts.values()):
                        patch['tokens'] = counts
                except Exception:
                    pass
            try:
                report.report(agent, session, kind, patch, cwd=state.get('cwd'), at=at)
                state['reported_at'] = max(at, state.get('reported_at', 0))
                sent += 1
            except (OSError, ValueError, sqlite3.Error) as error:
                log('report failed', agent, kind, error)
        if sent:
            state['seen_at'] = now
            state.pop('closed', None)
            if agent in sources.SOURCES:
                try:
                    transcript.sync(agent, session, str(path))  # dashboard chat, only if AXON_TRANSCRIPT opts in
                except Exception:
                    pass
        return sent

    # -- passes --------------------------------------------------------------------------

    def scan(self):
        present = set()
        for agent in self.agents:
            if agent in databases.DATABASES:
                present |= self.scan_databases(databases.DATABASES[agent])
                continue
            source = sources.SOURCES[agent]
            try:
                paths = list(source.files())
            except OSError:
                continue
            for path in paths:
                key = str(path)
                present.add(key)
                try:
                    info = path.stat()
                    record = self.files.get(key)
                    if record is None:
                        record = self.files[key] = self.discover(source, path, info.st_size, info.st_mtime)
                        self.save(key, record)
                    if info.st_size < record['offset']:
                        record['offset'] = 0  # rewritten: read again, staleness keeps old lines out
                        record['state']['from_start'] = False
                    if info.st_size == record['offset']:
                        continue
                    self.found = []
                    signals = self.read(source, path, record)
                    self.emit(agent, path, record['state'], signals)
                    if self.ferry:
                        self.ferry.offer(agent, record['state'], self.found, ended=any(s[0] == 'waiting' for s in signals))
                    self.save(key, record)
                except (OSError, sqlite3.Error) as error:
                    log('skipped', key, error)
        gone = [p for p, r in self.files.items() if r['agent'] in self.agents and p not in present]
        if gone:
            self.forget(gone)

    def scan_databases(self, source):
        """One record per database (its cursor) and one per session in it, keyed '<database>#<session>'."""
        now, present = self.clock(), set()
        for path in source.paths():
            base = str(path)
            present.add(base)
            sessions = {key: r for key, r in self.files.items() if key.startswith(base + '#')
                        and now - r['state'].get('seen_at', now) < RECENT}
            present.update(sessions)
            stamp = databases.stamp(path)
            if self.stamps.get(base) == stamp:
                continue
            record = self.files.setdefault(base, {'agent': source.agent, 'offset': 0, 'state': {}})
            tracked = [r['state']['session'] for r in sessions.values()]
            try:
                cursor, found, described = databases.look(source, path, record['state'].get('cursor'), tracked, now - STALE)
            except (OSError, sqlite3.Error) as error:
                if self.complaints.get(base) != str(error):  # busy or a new schema: try again, say it once
                    self.complaints[base] = str(error)
                    log('skipped', base, error)
                continue
            self.stamps[base] = stamp
            lines = {}
            for session, entry in found:
                lines.setdefault(session, []).append(entry)
            for session, info in described.items():
                key = base + '#' + session
                row = self.files.get(key) or {'agent': source.agent, 'offset': 0, 'state': {
                    'session': session, 'from_start': now - info['created'] <= STALE}}
                state, before = row['state'], json.dumps(row['state'], sort_keys=True)
                state['cwd'], state['tokens'] = info['cwd'] or state.get('cwd'), info['tokens']
                state['origin'] = info.get('origin')
                signals, shown = [], []
                for entry in lines.get(session, ()):
                    state['last_at'] = entry['at']
                    signals.extend(databases.line(entry, state))
                    shown += media.database(entry)
                self.emit(source.agent, key, state, signals)
                if not state.get('seen_at'):
                    continue  # history only
                if self.ferry and shown:
                    self.ferry.offer(source.agent, state, shown)
                self.files[key] = row
                present.add(key)
                if sources.titles_enabled():
                    self.name(source.agent, state, info['title'])
                    if info.get('opening') and not (state.get('title') or state.get('opening')):
                        state['opening'] = info['opening']
                        self.send(source.agent, state, 'progress', {'goal': info['opening']}, state.get('reported_at'))
                if info['ended'] and info['ended'] >= state.get('last_at', 0) and not state.get('closed'):
                    state['closed'] = True
                    self.send(source.agent, state, 'stopped', {'activity': 'exited', 'liveness': 'exited'})
                if json.dumps(state, sort_keys=True) != before:
                    self.save(key, row)
            if record['state'].get('cursor') != cursor:
                record['state']['cursor'] = cursor
                self.save(base, record)
        return present

    def liveness(self):
        """Close sessions whose agent has exited, and keep idle open ones from expiring.
        A session is only ever closed after it was once seen open, so a listing that does
        not cover some kind of session can never close it by mistake."""
        now = self.clock()
        if now - self.checked < LIVENESS_EVERY:
            return
        self.checked = now
        recent = [(p, r) for p, r in self.files.items()
                  if r['agent'] in ('claude', 'codex') and not r['state'].get('closed') and now - r['state'].get('seen_at', 0) < RECENT
                  and r['state'].get('session')]
        if not recent:
            return
        listing = self.claude_listing() if any(r['agent'] == 'claude' for _, r in recent) else None
        for path, record in recent:
            state, agent = record['state'], record['agent']
            if agent == 'claude':
                if listing is None:
                    continue
                alive = state['session'] in listing
            else:
                alive = self.codex_check(state['session'])
            changed = False
            if alive:
                if not state.get('seen_live'):
                    state['seen_live'] = changed = True
                if state.get('turn') == 'waiting' and now - state.get('kept_at', 0) >= KEEPALIVE:
                    state['kept_at'] = now
                    changed = True
                    self.send(agent, state, 'heartbeat', {'liveness': 'alive', 'lease_seconds': 3600})
            elif state.get('seen_live'):
                state['closed'] = changed = True
                self.send(agent, state, 'stopped', {'activity': 'exited', 'liveness': 'exited'})
            if changed:
                self.save(path, record)

    def titles(self):
        """Name sessions whose title lives in the app rather than the transcript."""
        now = self.clock()
        if now - self.titled < TITLES_EVERY or not sources.titles_enabled():
            return
        self.titled = now
        known = {}
        for path, record in self.files.items():
            state, agent = record['state'], record['agent']
            if agent not in ('claude', 'codex') or state.get('closed') or now - state.get('seen_at', 0) >= RECENT:
                continue
            if agent not in known:
                known[agent] = self.app_titles.read(agent)
            if self.name(agent, state, known[agent].get(state.get('session'))):
                self.save(path, record)

    def summaries(self):
        """Keep a line on each live session, and a title on those without one, if a model is configured."""
        if not self.summarizer:
            return
        now = self.clock()
        for job, answer, error in self.summarizer.results():
            self.summarizing.discard(job['key'])
            if error:
                self.summary_pause = now + SUMMARY_RETRY
                if self.complaints.get('summary') != error:
                    self.complaints['summary'] = error
                    log('summary failed', job['agent'], error)
            elif (record := self.files.get(job['key'])):
                self.complaints.pop('summary', None)
                self.describe(job, record['state'], *answer)
                self.save(job['key'], record)
        if now < self.summary_pause:
            return
        for key, record in self.files.items():
            state = record['state']
            if key in self.summarizing or state.get('closed') or not state.get('session') or not state.get('turn') \
                    or now - state.get('seen_at', 0) >= (RECENT if state.get('seen_live') else STALE) or state.get('summed') == self.moment(state):
                continue
            if state['turn'] != 'waiting':
                since = state.get('turned_at') or 0
                due = state['summed_at'] + SUMMARY_EVERY if state.get('summed_at', 0) > since else since + SUMMARY_FIRST
                if now < due:
                    continue
            self.summarizing.add(key)
            self.summarizer.ask({'agent': record['agent'], 'key': key, 'session': state['session'], 'at': now,
                                 'waiting': state['turn'] == 'waiting', 'moment': self.moment(state),
                                 'title': sources.shown(state)})

    @staticmethod
    def moment(state):
        return [state.get('turn'), state.get('turned_at'), state.get('last_at'), 'asks']  # the last part: what a summary says

    def describe(self, job, state, status, title, asks=False):
        state['summed'], state['summed_at'] = job['moment'], job['at']
        if state.get('closed') or self.moment(state)[:2] != job['moment'][:2]:
            return  # it has moved on meanwhile: the next summary says where to
        # Dated like the last report, and a heartbeat: saying what a session does is not activity.
        if status and [status, asks] != [state.get('status'), state.get('asks')]:
            state['status'], state['asks'] = status, asks
            patch = {'step': status, 'needs_you': asks} if job['waiting'] else {'step': status}
            self.send(job['agent'], state, 'heartbeat', patch, state.get('reported_at'))
        # Titles follow the conversation: apps name a session once, from its first words. A new one is
        # taken only at the end of a turn, so it does not flicker, and never over a name someone chose.
        named = state.get('title') or state.get('made_title')
        if title and title != sources.shown(state) and not state.get('pinned') and sources.openings_enabled() \
                and (job['waiting'] or not named):
            state['made_title'] = title
            self.send(job['agent'], state, 'progress', {'goal': title}, state.get('reported_at'))

    def changed(self, state, now):
        """What the session changed in its checkout since first seen there, or None (see changes.py)."""
        if not self.count_changes or not state.get('cwd'):
            return None
        try:
            base, top = state.get('git') or {}, changes.root(state['cwd'])
            if top != base.get('root'):  # first sight here, or it moved to another checkout: count from now
                state['git'] = changes.baseline(state['cwd'], now) or {'root': None}
                return None
            if not top:
                return None
            shared = any(r['state'] is not state and (r['state'].get('git') or {}).get('root') == base['root']
                         and not r['state'].get('closed') and now - r['state'].get('seen_at', 0) < SHARED_WITHIN
                         for r in self.files.values())
            return changes.measure(base, shared)
        except Exception as error:  # counting is extra: it must never cost a report
            log('changes not counted:', error)
            return None

    @staticmethod
    def placed(state, patch):
        where = sources.place(state)
        return {**patch, 'watched': True, **({'topic': where} if where else {})}

    def name(self, agent, state, title):
        title = sources.masked((title or '').strip())[:400]
        if not title or title == state.get('app_title'):
            return False
        if state.get('app_title'):
            state['pinned'] = True  # apps title a session once: a later change is someone renaming it
        state['title'] = state['app_title'] = title
        if state.get('made_title') and not state.get('pinned'):
            return True  # a first app title after the model's, which has seen more of the conversation
        # Dated like the last report: a name is not activity, and must not outrun lines still to be read.
        at = state.get('reported_at') or max(state.get('seen_at', 0), state.get('kept_at', 0))
        self.send(agent, state, 'progress', {'goal': title}, at)
        return True

    def send(self, agent, state, kind, patch, at=None):
        try:
            event = report.report(agent, state['session'], kind, self.placed(state, patch), cwd=state.get('cwd'), at=at)
            state['reported_at'] = max(event['at'], state.get('reported_at', 0))
        except (OSError, ValueError, sqlite3.Error) as error:
            log('report failed', agent, kind, error)

    def once(self):
        self.scan()
        if self.ferry:
            self.ferry.tick()
        self.titles()
        self.liveness()
        self.summaries()

    def run(self, interval=2.0):
        log('watching', ', '.join(self.agents) or 'nothing', 'from', self.path.parent)
        if self.summarizer:
            log('summaries by', self.summarizer.model, 'at', self.summarizer.url)
        if (both := plugin_hooks_present()):
            log('warning: Axon plugin hooks are still installed for', ', '.join(both),
                '- sessions will be reported twice; see "Removing the old plugins" in watcher/README.md')
        reply.start(log)
        updater = update.Updater(log)
        if update.enabled():
            log('following the version the server runs')
        while True:
            try:
                self.once()
            except Exception as error:  # one bad pass never stops the watcher
                log('pass failed', repr(error))
            if updater.due():
                return  # the service starts the new version
            time.sleep(interval)
