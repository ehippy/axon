"""Ferry what agents show to the dashboard: files they shared, and the newest picture they looked at.

Off unless AXON_MEDIA names kinds: `shared` (files a Claude session handed you with SendUserFile, or
a Hermes session sent with a MEDIA line, and pictures you sent Hermes),
`screenshots` (images in tool results: browser, simulator and desktop screenshots, pictures it read),
or `all`. Pictures cannot be masked the way text is, so whatever was on screen goes along.

Shared files are read from disk when their line is seen, before a scratchpad is cleared; only
pictures, PDFs and short videos are taken, at most 8 MB each. Screenshots come out of the transcript
itself. A turn can take dozens, so one goes at once, then at most one a minute, and the last one when
the turn ends: the dashboard always ends up with the newest. Uploads use this host's credential and
run in the background; one the server refuses, or cannot take for five minutes, is dropped.
"""
import base64
import json
import os
from pathlib import Path
import queue
import threading
import time
import urllib.error
import urllib.request

from axon_reporter import credentials, report
from . import sources

KINDS = {'shared': 'shared', 'screenshot': 'screenshot', 'screenshots': 'screenshot'}
SHARE_TOOLS = {'SendUserFile'}
SUFFIXES = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.pdf', '.mp4', '.webm', '.mov'}
LIMIT = 8 << 20
STALE = 900            # like lifecycle lines: older media is history, not something happening
SCREENSHOT_EVERY = 60  # at most one screenshot per session this often, the newest
GIVE_UP = 300          # stop retrying an upload after this long
BACKLOG = 64


def kinds():
    wanted = {w.strip().lower() for w in (report.setting('AXON_MEDIA') or '').replace(' ', ',').split(',')}
    if 'all' in wanted:
        return {'shared', 'screenshot'}
    return {KINDS[w] for w in wanted if w in KINDS}


def claude(line, state, at):
    """Media one Claude transcript line holds: (kind, id, at, fields), with a path or base64 data."""
    if line.get('isSidechain') or line.get('isMeta') or not line.get('uuid'):
        return []
    message = line.get('message') if isinstance(line.get('message'), dict) else {}
    blocks = [b for b in message.get('content') or [] if isinstance(b, dict)] if isinstance(message.get('content'), list) else []
    found = []
    if line.get('type') == 'assistant':
        for block in blocks:
            arguments = block.get('input') if isinstance(block.get('input'), dict) else {}
            if block.get('type') != 'tool_use' or block.get('name') not in SHARE_TOOLS:
                continue
            caption = arguments.get('caption') if isinstance(arguments.get('caption'), str) else ''
            found += shared('%s-%s' % (line['uuid'], block.get('id', '')), arguments.get('files') or [], at,
                            state.get('cwd'), caption)
    elif line.get('type') == 'user':
        images = []
        for block in blocks:
            if block.get('type') == 'tool_result' and isinstance(block.get('content'), list):
                images += [c.get('source') for c in block['content'] if isinstance(c, dict) and c.get('type') == 'image']
        images = [s for s in images if isinstance(s, dict) and s.get('type') == 'base64' and isinstance(s.get('data'), str)]
        if images:
            found.append(('screenshot', line['uuid'], at, {'data': images[-1]['data']}))
    return found


def shared(prefix, paths, at, cwd=None, caption=''):
    """Shared-file items for these paths, keeping only the kinds the dashboard shows."""
    found = []
    for i, name in enumerate(paths):
        if isinstance(name, str) and Path(name).suffix.lower() in SUFFIXES:
            path = Path(name).expanduser()
            if not path.is_absolute() and cwd:
                path = Path(cwd) / path
            found.append(('shared', '%s-%d' % (prefix, i), at, {'path': str(path), 'caption': caption}))
    return found


def database(entry):
    """Shared-file items one line from an agent's database names (Hermes MEDIA and @image paths)."""
    return shared('m%s' % entry.get('message'), entry.get('media') or [], entry.get('at'))


def post(server, source, key, credential, body):
    """True once stored or refused for good (400), False to try again later."""
    request = urllib.request.Request(f'{server}/sessions/{source}/{key}/media', data=json.dumps(body).encode(),
                                     headers={'Authorization': 'Bearer ' + credential, 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=20):
            return True
    except urllib.error.HTTPError as error:
        return error.code in (400, 413)  # not a kind the server keeps: sending it again will not help
    except OSError:
        return False


class Ferry:
    def __init__(self, wanted, credential, log, clock=time.time, send=post, background=True):
        self.wanted, self.credential, self.log, self.clock, self.send = wanted, credential, log, clock, send
        self.server = (report.setting('AXON_SERVER') or 'http://%s:8510' % report.setting('AXON_BROKER', 'localhost')).rstrip('/')
        self.held, self.sent_at = {}, {}  # (agent, session) -> newest screenshot not yet sent; when one last went
        self.queue = queue.Queue(BACKLOG)
        self.complained = False
        if background:
            threading.Thread(target=self.run, daemon=True, name='media').start()

    @classmethod
    def configured(cls, log, **options):
        wanted = kinds()
        if not wanted:
            return None
        credential = credentials.read_credential()
        if not credential:
            log('media is off: this host has no credential; run `axon-watch enroll`')
            return None
        log('ferrying', ' and '.join(sorted(wanted)), 'to', report.setting('AXON_SERVER') or report.setting('AXON_BROKER', 'localhost'))
        return cls(wanted, credential, log, **options)

    def offer(self, agent, state, found, ended=False):
        """Take what a pass read from one session's file; `ended` when its turn just finished."""
        now, session = self.clock(), state.get('session')
        if not session:
            return
        key = (agent, session)
        for kind, ident, at, fields in found:
            if kind not in self.wanted or at is None or now - at > STALE:
                continue
            item = {'agent': agent, 'session': session, 'id': ident[:128], 'at': min(at, now), 'kind': kind, **fields}
            if kind == 'shared':
                self.put(item)
            elif now - self.sent_at.get(key, 0) >= SCREENSHOT_EVERY:
                self.held.pop(key, None)
                self.sent_at[key] = now
                self.put(item)
            else:
                self.held[key] = item
        if ended and key in self.held:
            self.sent_at[key] = now
            self.put(self.held.pop(key))

    def tick(self):
        """Send held screenshots whose minute is up, so a quiet session still shows its last one."""
        now = self.clock()
        for key in [k for k in self.held if now - self.sent_at.get(k, 0) >= SCREENSHOT_EVERY]:
            self.sent_at[key] = now
            self.put(self.held.pop(key))

    def put(self, item):
        try:
            self.queue.put_nowait(item)
        except queue.Full:
            self.log('media backlog full; dropped', item['kind'])

    @staticmethod
    def body(item):
        """The upload, or None for a shared file that is gone, too big, or not a file."""
        fields = {k: item[k] for k in ('id', 'at', 'kind')}
        if 'path' in item:
            path = Path(item['path'])
            try:
                if not path.is_file() or path.stat().st_size > LIMIT:
                    return None
                data = path.read_bytes()
            except OSError:
                return None
            fields.update(name=path.name[:200], data=base64.b64encode(data).decode())
        else:
            fields['data'] = item['data']
        if item.get('caption'):
            fields['caption'] = sources.masked(item['caption'].strip())[:400]
        return fields

    def deliver(self, item):
        """One attempt; True when done with the item, delivered or not deliverable."""
        if 'body' not in item:
            item['body'] = self.body(item)
            if item['body'] is None:
                return True
        source, key, _ = report.identity(item['agent'], str(item['session']))
        if self.send(self.server, source, key, self.credential, item['body']):
            if self.complained:
                self.complained = False
                self.log('media uploads resumed')
            return True
        if not self.complained:
            self.complained = True
            self.log('media upload waiting: server unavailable or session not known yet')
        return self.clock() - item['at'] > GIVE_UP

    def run(self):
        waiting = []
        while True:
            try:
                waiting.append(self.queue.get(timeout=5 if waiting else None))
            except queue.Empty:
                pass
            # The session may not have reached the server yet: try the rest again a little later.
            waiting = [item for item in waiting if not self.safely(item)]
            if waiting:
                time.sleep(2)

    def safely(self, item):
        try:
            return self.deliver(item)
        except Exception as error:  # one bad file must not end media for the host
            self.log('media upload failed', repr(error))
            return True
