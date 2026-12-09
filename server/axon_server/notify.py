"""Tell the owner about a question that is still unanswered: on a Glass mirror, or on a phone through ntfy.

Off unless a target is configured (--notify). A question is raised once, after it has waited
--notify-after seconds, so one answered at the keyboard stays quiet. On the mirror the note is taken
down again once the session no longer needs anyone. What was raised is kept in the journal's
database, so a restart repeats nothing.
"""
import json
import logging
from pathlib import Path
import time
import urllib.request
from urllib.parse import urlsplit

PASS = 5
RETRY = 60
TIMEOUT = 5
TTL = 86400  # journal.NEEDS_YOU: after a day the question stops counting
KINDS = ('mirror', 'ntfy')
NAMES = {'claude': 'Claude', 'codex': 'Codex', 'hermes': 'Hermes', 'opencode': 'OpenCode', 'pi': 'Pi'}


def targets(values, token_files=()):
    """[(kind, url, token file)] from repeated KIND=URL and KIND=FILE options."""
    files = {}
    for value in token_files:
        kind, _, path = value.partition('=')
        if kind not in KINDS or not path:
            raise ValueError('--notify-token-file must be one of %s, then =FILE' % ', '.join(KINDS))
        files[kind] = path
    out = []
    for value in values:
        kind, _, url = value.partition('=')
        parts = urlsplit(url)
        if kind not in KINDS or parts.scheme not in ('http', 'https') or not parts.netloc:
            raise ValueError('--notify must be mirror=URL or ntfy=URL/TOPIC')
        if kind == 'ntfy' and len(parts.path.strip('/').split('/')) != 1 or kind == 'ntfy' and not parts.path.strip('/'):
            raise ValueError('--notify ntfy= needs a topic, as in https://ntfy.example/axon')
        if kind in [k for k, _, _ in out]:
            raise ValueError('--notify takes each kind once')
        out.append((kind, url.rstrip('/'), files.get(kind)))
    return out


def words(row):
    """(title, body) of one question, readable from across a room."""
    who = NAMES.get(row.get('agent'), row.get('agent') or 'An agent')
    about = row.get('project') or row.get('topic')
    title = (who + ' needs you' + (': ' + about if about else ''))[:80]
    said = row.get('blocker') if row.get('effective_state') == 'blocked' else row.get('step')
    detail = ', '.join(t for t in (row.get('goal'), row.get('machine') and 'on ' + row['machine']) if t)
    return title, '\n'.join(t for t in (said, detail) if t) or title


def request(method, url, payload, token_file):
    headers = {'Content-Type': 'application/json'}
    if token_file:
        headers['Authorization'] = 'Bearer ' + Path(token_file).expanduser().read_text().strip()
    with urllib.request.urlopen(urllib.request.Request(url, json.dumps(payload).encode(), headers, method=method), timeout=TIMEOUT) as response:
        response.read()


class Notifier:
    def __init__(self, journal, targets, after=120, page=None, clock=time.time, request=request):
        self.journal, self.targets, self.after, self.page = journal, targets, after, (page or '').rstrip('/')
        self.clock, self.request = clock, request
        self.pause, self.complaint = {}, {}
        with journal.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS notified (kind TEXT, source TEXT, session TEXT, seen_at REAL, sent_at REAL,
                          PRIMARY KEY(kind,source,session))''')

    def raise_it(self, target, row):
        kind, url, token = target
        title, body = words(row)
        if kind == 'mirror':
            self.request('POST', url + '/api/notify', {'level': 'notice', 'title': title, 'body': body, 'key': self.key(row['session']), 'ttl': TTL}, token)
        else:
            base, _, topic = url.rpartition('/')
            link = {'click': '%s/#view=today&source=%s&session=%s' % (self.page, row['source'], row['session'])} if self.page else {}
            self.request('POST', base, {'topic': topic, 'title': title, 'message': body, **link}, token)

    def take_down(self, target, session):
        if target[0] == 'mirror':
            self.request('DELETE', target[1] + '/api/notify', {'which': self.key(session)}, target[2])

    @staticmethod
    def key(session):
        return 'axon-' + session[:16]

    def once(self):
        now = self.clock()
        asking = {(s['source'], s['session']): s for s in self.journal.sessions() if s.get('needs_you') and not s.get('project_hidden')}
        for target in self.targets:
            kind = target[0]
            if now < self.pause.get(kind, 0):
                continue
            with self.journal.connect() as db:
                known = {(r['source'], r['session']): r for r in db.execute('SELECT * FROM notified WHERE kind=?', (kind,))}
                db.executemany('INSERT INTO notified VALUES(?,?,?,?,NULL)', [(kind, *who, now) for who in asking if who not in known])
            try:
                for who, row in known.items():
                    if who not in asking:
                        if row['sent_at']:
                            self.take_down(target, who[1])
                        self.store('DELETE FROM notified WHERE kind=? AND source=? AND session=?', kind, *who)
                    elif not row['sent_at'] and now - row['seen_at'] >= self.after:
                        self.raise_it(target, asking[who])
                        self.store('UPDATE notified SET sent_at=? WHERE kind=? AND source=? AND session=?', now, kind, *who)
                self.complaint.pop(kind, None)
            except Exception as error:  # an unreachable mirror or phone service must not stop the others
                self.pause[kind] = now + RETRY
                if str(error) != self.complaint.get(kind):
                    self.complaint[kind] = str(error)
                    logging.warning('Could not notify %s: %s: %s', kind, type(error).__name__, error)

    def store(self, sql, *values):
        with self.journal.connect() as db:
            db.execute(sql, values)

    def run(self, stop):
        while not stop.is_set():
            try:
                self.once()
            except Exception:
                logging.exception('Notification pass failed')
            stop.wait(PASS)
