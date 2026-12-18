#!/usr/bin/env python3
"""Serve the dashboard on invented sessions, for screenshots and for trying it without agents.

Nothing here is real and nothing is kept. --scene picks the moment: the question is not asked yet
(before), is waiting (asks), or has been answered (answered).
"""
import argparse
import hashlib
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import struct
import sys
import tempfile
import time
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'server'), str(ROOT / 'packages/python/axon_protocol')]
from axon_server.digest import Digests, material
from axon_server.journal import Journal, handler

MIN, HOUR = 60, 3600
KINDS = {'studio': 'desktop', 'laptop': 'laptop', 'rack': 'server'}
# agent, host, project, title, state now, [(seconds ago, status line), ...]
SESSIONS = [
    ('claude', 'studio', 'tidepool', 'Add offline sync to the field app', 'question',
     [(52 * MIN, 'Reading how surveys are stored on the phone'), (31 * MIN, 'Writing the sync queue and its retry rules'),
      (9 * MIN, 'Testing sync with the network switched off'), (2 * MIN, 'Needs a choice: keep the newest edit, or ask when two phones disagree')]),
    ('codex', 'laptop', 'tidepool', 'Speed up the species search', 'working',
     [(24 * MIN, 'Measuring where a slow search spends its time'), (4 * MIN, 'Adding an index on common names; search is down to 40 ms')]),
    ('hermes', 'rack', None, 'Nightly backup check', 'working',
     [(12 * MIN, 'Comparing last night\'s backup with the live files'), (1 * MIN, 'Restoring three sample folders to test the backup')]),
    ('pi', 'laptop', 'lantern', 'Dim the porch lights at sunset', 'working',
     [(17 * MIN, 'Reading the sunset times from the almanac file'), (3 * MIN, 'Fading the lights over ten minutes instead of switching')]),
    ('claude', 'studio', 'lantern', 'Fix the flickering hallway sensor', 'waiting',
     [(2.2 * HOUR, 'Found the sensor reporting twice per second'), (1.6 * HOUR, 'Fixed the flicker and added a test for it')]),
    ('opencode', 'rack', 'paperboat', 'Write the printing guide', 'waiting',
     [(3 * HOUR, 'Drafting the folding diagrams'), (2.4 * HOUR, 'Finished the printing guide with six diagrams')]),
    ('claude', 'studio', 'tidepool', 'Review the photo upload change', 'ended',
     [(6 * HOUR, 'Reviewed photo uploads; found one missing size limit')]),
    ('codex', 'laptop', 'paperboat', 'Update the packing list template', 'ended', [(8 * HOUR, 'Updated the packing list and its preview')]),
    ('pi', 'rack', 'lantern', 'Collect a week of sensor readings', 'ended', [(11 * HOUR, 'Collected seven days of readings into one table')]),
]
PROJECTS = {
    'tidepool': ('Offline sync nearly done; species search much faster',
                 ['Surveys are now saved on the phone and sent when it is back online', 'Species search answers in 40 ms, down from 900 ms',
                  'Photo uploads were reviewed; one size limit was missing']),
    'lantern': ('Hallway sensor fixed, sunset dimming under way',
                ['The hallway sensor no longer flickers, with a test to keep it that way', 'Porch lights will fade over ten minutes at sunset',
                 'A week of sensor readings is in one table']),
    'paperboat': ('Printing guide finished', ['The printing guide has six folding diagrams', 'The packing list template and its preview are updated']),
}
# What each session changed in its checkout, by title.
CHANGES = {'Add offline sync to the field app': (612, 148, 14, 3, 2, {'TypeScript': 540, 'SQL': 132, 'Markdown': 88}),
           'Speed up the species search': (46, 12, 3, 1, 0, {'Python': 40, 'SQL': 18}),
           'Dim the porch lights at sunset': (88, 31, 4, 0, 4, {'Python': 104, 'YAML': 15}),
           'Fix the flickering hallway sensor': (23, 9, 2, 1, 0, {'C++': 32}),
           'Write the printing guide': (410, 6, 8, 2, 0, {'Markdown': 380, 'SVG': 36})}
# What Axon would have written of each session, had a model been configured to read its status lines.
SENTENCES = {
    'Add offline sync to the field app': [
        'Put surveys on the phone so they survive a dead signal, with a queue that retries on its own.',
        'Tested it by switching the network off, so the sync path is proven rather than assumed.',
        'It needs you to choose what wins when two phones disagree: keep the newest edit, or ask.'],
    'Speed up the species search': [
        'Measured where a species search spent its time, then indexed common names.',
        'Search now answers in about 40 ms, down from nearly a second.'],
    'Nightly backup check': [
        'Compared last night\'s backup against the live files and restored three folders to prove it reads back.',
        'Nothing is reported missing so far.'],
    'Dim the porch lights at sunset': [
        'Reads sunset times from the almanac file and fades the porch lights over ten minutes instead of switching them.',
        'The fade is written; it has not been seen running yet.'],
    'Fix the flickering hallway sensor': [
        'The hallway sensor was reporting twice a second; that is fixed, with a test to keep it fixed.',
        'It is waiting for you to say whether to deploy it.'],
    'Write the printing guide': [
        'Wrote the paperboat printing guide, including six folding diagrams.',
        'It is waiting for you to look at the diagrams.'],
    'Review the photo upload change': [
        'Reviewed the photo upload change and found one missing size limit.',
        'Nothing was changed in the checkout: the review is the whole of it.'],
    'Update the packing list template': [
        'Updated the packing list template and its preview.'],
    'Collect a week of sensor readings': [
        'Collected seven days of sensor readings into one table.'],
}
# Two sessions have something to look at, so the details show what a host ferries.
PICTURES = {'Add offline sync to the field app': [('sync-queue.png', 'The retry queue, empty after a forced sync'),
                                                  ('field-app-offline.png', 'The app with the network switched off')],
            'Dim the porch lights at sunset': [('porch-fade.png', 'Measured brightness every minute through the fade')]}


def png(seed, width=320, height=200):
    """A small picture that is not a solid block, made without any image library."""
    bars = [[(24 + (seed * 37 + n * 53) % 90) for _ in range(3)] for n in range(9)]
    rows = b''
    for y in range(height):
        row = b'\x00'
        for x in range(width):
            bar = int(x / (width / len(bars)))
            floor = height - (y - 20)
            on = floor > 30 + (seed + bar * 17) % 120 and x % (width / len(bars)) < width / len(bars) - 8
            row += bytes(bars[bar] if on else (17, 19, 18))
        rows += row
    raw = zlib.compress(rows, 9)

    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', raw) + chunk(b'IEND', b''))


def ferry(journal, now):
    """Put two pictures where a host would have ferried them, so the demo has visuals to show."""
    rows = []
    for n, (agent, host, project, title, state, said) in enumerate(SESSIONS):
        for i, (name, caption) in enumerate(PICTURES.get(title, [])):
            data, ident = png(n * 7 + i), 'demo-media-%d-%d' % (n, i)
            digest = hashlib.sha256(data).hexdigest()
            path = journal.media_path(digest)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            key = hashlib.sha256(title.encode()).hexdigest()[:24]
            rows.append(('%s-%s' % (agent, host), key, ident, now - (n + 1) * HOUR - i * MIN,
                         'screenshot', caption, name, 'image/png', len(data), digest))
    with journal.connect() as db:
        db.executemany('INSERT OR REPLACE INTO media VALUES(?,?,?,?,?,?,?,?,?,?)', rows)


AGENTS = {('studio', 'claude'): 'Offline sync for tidepool, and a sensor fix for lantern', ('laptop', 'codex'): 'Faster species search in tidepool',
          ('laptop', 'pi'): 'Sunset dimming for lantern', ('rack', 'hermes'): 'Testing that last night\'s backup can be restored',
          ('rack', 'opencode'): 'Wrote the paperboat printing guide', ('rack', 'pi'): 'Collected sensor readings for lantern'}


def fill(journal, scene):
    now = time.time()
    for n, (agent, host, project, title, state, said) in enumerate(SESSIONS):
        who = {'source': '%s-%s' % (agent, host), 'session': hashlib.sha256(title.encode()).hexdigest()[:24], 'version': 1}
        base = {'agent': agent, 'machine': host, 'machine_kind': KINDS[host], 'goal': title, 'watched': True,
                **({'project': project, 'project_id': hashlib.sha256(project.encode()).hexdigest()} if project else {'topic': 'home folder'})}
        if state != 'ended':  # running totals as the agent counts them: sent (mostly cached context), received
            spent = 40000 * (n + 3) * len(said)
            base['tokens'] = {'input': spent, 'cached': spent * 9 // 10, 'output': spent // 30}
        if title in CHANGES:
            added, removed, files, commits, uncommitted, languages = CHANGES[title]
            base['changes'] = {'added': added, 'removed': removed, 'files': files, 'commits': commits,
                               'uncommitted': uncommitted, 'languages': languages}

        def tell(kind, ago, **data):
            tell.count += 1
            journal.ingest({**who, 'id': 'demo-%d-%d' % (n, tell.count), 'kind': kind, 'at': now - ago, 'data': {**base, **data}})
        tell.count = 0
        asks = state == 'question'
        tell('start', said[0][0] + MIN, state='working', user_turn=True)
        for ago, step in said[:-1] if asks and scene == 'before' else said:
            tell('heartbeat', ago, step=step)
        if asks and scene == 'asks':
            tell('waiting', said[-1][0], state='waiting', step=said[-1][1], needs_you=True)
        elif asks and scene == 'answered':
            tell('progress', 20, state='working', user_turn=True)
            tell('heartbeat', 5, step='Asking when two phones disagree; building the side-by-side view')
        elif state == 'waiting':
            tell('waiting', said[-1][0], state='waiting', step=said[-1][1], lease_seconds=3600)
        elif state == 'ended':
            tell('stopped', said[-1][0], state='stopped', step=said[-1][1])
        if state in ('working', 'waiting', 'question'):
            tell('heartbeat', 0, lease_seconds=3600)


class DemoDigests(Digests):
    """The digests above, with no model behind them."""
    def __init__(self, journal):
        super().__init__(journal, 'http://demo.invalid', 'demo')
        ids = {s['project']: s['project_key'] for s in journal.sessions() if s.get('project_key')}
        rows = [('project', ids[name], headline, bullets) for name, (headline, bullets) in PROJECTS.items()]
        rows += [('agent', '/'.join(key), headline, [headline]) for key, headline in AGENTS.items()]
        rows += [('session', '%s/%s' % (s['source'], s['session']), '', SENTENCES[s['goal']])
                 for s in journal.sessions() if s.get('goal') in SENTENCES]
        scopes = material(journal, time.time())
        with journal.connect() as db:
            db.executemany('INSERT OR REPLACE INTO digests VALUES(?,?,?,?,?)',
                           [(kind, key, time.time(), hashlib.sha256(scopes[kind, key]['text'].encode()).hexdigest() if kind == 'session' else '',
                             json.dumps({'sentences': b} if kind == 'session' else {'headline': h, 'bullets': b}))
                            for kind, key, h, b in rows])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--port', type=int, default=8599)
    p.add_argument('--scene', choices=('before', 'asks', 'answered'), default='asks')
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix='axon-demo-') as home:
        journal = Journal(Path(home) / 'demo.sqlite3')
        fill(journal, args.scene)
        ferry(journal, time.time())
        print('http://127.0.0.1:%d/' % args.port, flush=True)
        try:
            ThreadingHTTPServer(('127.0.0.1', args.port), handler(journal, digests=DemoDigests(journal))).serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
