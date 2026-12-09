"""Deliver replies written on the dashboard by resuming the session they are for. Off unless
AXON_WATCH_REPLY names agents, such as claude,codex,pi, or all.

The host asks the server for replies, so nothing here listens. The server hands one over only for a
session whose owner allowed it, and only to this host's own credential. The session is then continued
with the agent's own resume command, never while something has it open, and never with a flag that
skips the agent's permission checks. See runner/README.md for what each agent's check is.
"""
import threading
import time

from axon_reporter import credentials, report

RETRY = 15


def agents():
    from axon_runner import config
    wanted = {name.strip().lower() for name in (report.setting('AXON_WATCH_REPLY') or '').split(',')}
    return [a for a in config.RESUME_AGENTS if a in wanted or 'all' in wanted]


def loop(names, credential, log):
    from axon_runner import cli, config, resume
    policy = config.load()
    policy.resume = {'permission_mode': 'dontAsk', 'sandbox': 'workspace-write', **(policy.resume or {}), 'agents': names}
    server = report.setting('AXON_SERVER') or 'http://%s:8510' % report.setting('AXON_BROKER', 'localhost')
    down = False
    while True:
        def said(line):
            if not line.startswith('server unavailable'):
                log(line)
        try:
            outcome = resume.run_once(server, report.machine_identity(), credential, policy, 50, cli.post, log=said, log_dir=cli.log_dir())
            error = 'server unavailable' if outcome == 'unavailable' else None
        except Exception as problem:  # one bad reply must not end replies for the host
            error = repr(problem)
        if error and not down:
            log('replies paused:', error)
        down = bool(error)
        if error:
            time.sleep(RETRY)


def start(log):
    if not (report.setting('AXON_WATCH_REPLY') or '').strip():
        return None
    try:
        names = agents()
        credential = credentials.read_credential()
    except (ImportError, OSError) as error:
        log('replies are off:', error)
        return None
    if not names or not credential:
        log('replies are off:', 'this host has no credential; run `axon-watch enroll`' if names else 'AXON_WATCH_REPLY names no known agent')
        return None
    log('delivering replies to', ', '.join(names))
    thread = threading.Thread(target=loop, args=(names, credential, log), daemon=True, name='replies')
    thread.start()
    return thread
