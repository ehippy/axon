"""axon-watch: run the transcript watcher, or install it as a user service."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

from axon_reporter import credentials, report
from . import watch

DEPLOY = Path(__file__).resolve().parents[1] / 'deploy'
SCRIPT = Path(__file__).resolve().parents[1] / 'axon-watch'
UNIT = Path.home() / '.config/systemd/user/axon-watch.service'
PLIST = Path.home() / 'Library/LaunchAgents/org.axon.watch.plist'
LABEL = 'org.axon.watch'


def service_plan():
    """(path, text, commands to start it, commands to stop it) for this platform."""
    values = {'python': sys.executable, 'script': str(SCRIPT), 'path': os.environ.get('PATH', ''),
              'log': str(report.spool_path().parent / 'watch.log')}
    if sys.platform == 'darwin':
        domain = 'gui/%d' % os.getuid()
        text = (DEPLOY / 'org.axon.watch.plist').read_text().format(**values)
        return (PLIST, text, [['launchctl', 'bootout', domain + '/' + LABEL], ['launchctl', 'bootstrap', domain, str(PLIST)]],
                [['launchctl', 'bootout', domain + '/' + LABEL]])
    text = (DEPLOY / 'axon-watch.service').read_text().format(**values)
    return (UNIT, text, [['systemctl', '--user', 'daemon-reload'], ['systemctl', '--user', 'enable', '--now', 'axon-watch.service'],
                         ['systemctl', '--user', 'restart', 'axon-watch.service']],
            [['systemctl', '--user', 'disable', '--now', 'axon-watch.service']])


def install(apply):
    path, text, start, _ = service_plan()
    print('write', path)
    for command in start:
        print('run  ', shlex.join(command))
    if (both := watch.plugin_hooks_present()):
        print('note: Axon plugin hooks are still installed for %s; remove them first or every session is reported twice:'
              % ', '.join(both))
        print('      see "Removing the old plugins" in watcher/README.md')
    if not apply:
        print('(plan only; add --apply)')
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    for command in start:
        subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return 0


def uninstall(apply):
    path, _, _, stop = service_plan()
    for command in stop:
        print('run  ', shlex.join(command))
    print('remove', path)
    if not apply:
        print('(plan only; add --apply)')
        return 0
    for command in stop:
        subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    path.unlink(missing_ok=True)
    return 0


def status():
    watcher = watch.Watcher()
    rows = []
    for path, record in sorted(watcher.files.items(), key=lambda item: -item[1]['state'].get('seen_at', 0)):
        state = record['state']
        if state.get('seen_at'):
            rows.append({'agent': record['agent'], 'turn': state.get('turn'), 'closed': bool(state.get('closed')),
                         'seen_at': round(state['seen_at']), 'project': Path(state.get('cwd') or '').name})
    print(json.dumps({'agents': watcher.agents, 'files': len(watcher.files), 'plugin_hooks': watch.plugin_hooks_present(),
                      'recent': rows[:20]}, indent=2))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog='axon-watch', description=__doc__)
    sub = parser.add_subparsers(dest='command')
    run = sub.add_parser('run', help='follow transcripts until stopped (the default)')
    run.add_argument('--interval', type=float, default=2.0)
    sub.add_parser('once', help='one pass, then exit')
    sub.add_parser('enroll', help='get this host the credential replies need')
    sub.add_parser('status', help='what the watcher has seen recently')
    for name in ('install', 'uninstall'):
        sub.add_parser(name, help=name + ' the user service').add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    if args.command == 'install':
        return install(args.apply)
    if args.command == 'uninstall':
        return uninstall(args.apply)
    if args.command == 'enroll':
        print('credential stored in', credentials.enroll())
        return 0
    if args.command == 'status':
        return status()
    if args.command == 'once':
        watch.Watcher().once()
        report.drain()
        return 0
    watch.Watcher().run(getattr(args, 'interval', 2.0))
    return 0
