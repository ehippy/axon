"""Turn agent transcript lines into lifecycle signals.

Read from each line: its type, session id, cwd, branch, timestamp, tool names, a turn's
stop reason, and the session's title. A session without a title is named by the opening words
of its first prompt, with secrets masked (see opening()); no other prompt text is kept or sent.
Replies, thinking, tool arguments and tool output are passed over. (summary.py, off by default,
reads prompts and replies for a model of your choice.)

A parser takes one decoded line and the file's state dict, updates the state, and returns
a list of (kind, patch, at) signals. The watcher decides which of them are fresh enough to
send; parsers never report anything themselves.
"""
import json
import os
from pathlib import Path
import re
import sys

from axon_reporter.report import tool_activity, setting
from axon_reporter.transcript import MASK, WRAPPERS, known_secrets, redact, timestamp

INTERRUPTED = '[Request interrupted by user'
OPENING = 80  # characters of a first prompt that may name a session
# Said in prose, as titles and prompts do: "change the password to hunter2", "the PIN is 1234".
SPOKEN = re.compile(r'(?i)(\b(?:password|passwd|passcode|passphrase|pin|secret|token|api key|credentials?)\b[^.\n]{0,40}?'
                    r'\s(?:to|is|as|was|with|be)\s+)\S+')
CODEX_TOOLS = {'function_call', 'custom_tool_call', 'local_shell_call', 'web_search_call', 'tool_search_call'}


def claude_home():
    return Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude')


def codex_home():
    return Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')


def titles_enabled():
    """Claude's generated title stands in for the goal agents used to write; AXON_WATCH_TITLES=0 keeps it home."""
    return setting('AXON_WATCH_TITLES', '1').strip().lower() not in ('0', 'false', 'no', 'off')


def openings_enabled():
    """AXON_WATCH_TITLES=app sends the titles apps made, but never words from a prompt."""
    return titles_enabled() and setting('AXON_WATCH_TITLES', '1').strip().lower() != 'app'


def masked(text):
    """Best effort, for every title: apps write them from the conversation, secrets included."""
    return SPOKEN.sub(lambda m: m.group(1) + MASK, redact(text, known_secrets()))


def opening(text):
    """The first line of a prompt, masked and cut to a title's length; '' if it says nothing usable."""
    if not isinstance(text, str) or text.lstrip().startswith(('[{', '{"')) or not openings_enabled():
        return ''
    # Mask before cutting, so that half a secret is never left unrecognized.
    for line in masked(text[:4000]).splitlines():
        line = ' '.join(line.strip().lstrip('#>*- ').split())
        if any(c.isalpha() for c in line) and not line.startswith('<'):
            return line if len(line) <= OPENING else line[:OPENING].rsplit(' ', 1)[0].rstrip(' ,;:.') + '…'
    return ''


def content_text(content):
    if isinstance(content, str):
        return content
    blocks = content if isinstance(content, list) else []
    return next((b['text'] for b in blocks if isinstance(b, dict) and isinstance(b.get('text'), str) and b['text'].strip()), '')


def place(state):
    """What to show for a session outside any git checkout: its folder's name, else where it came from."""
    if not state.get('cwd'):
        return state.get('origin') or ''
    cwd = Path(state['cwd'])
    if any((folder / '.git').exists() for folder in (cwd, *cwd.parents)):
        return ''
    return 'home folder' if cwd == Path.home() else cwd.name[:400]


def claude_desktop_home():
    """Where the Claude desktop app keeps one small record per Code session, title included."""
    base = 'Library/Application Support/Claude' if sys.platform == 'darwin' else '.config/Claude'
    return Path(os.environ.get('AXON_CLAUDE_DESKTOP_HOME') or Path.home() / base)


class AppTitles:
    """Session titles the apps keep outside the transcript: Codex's thread names, and the desktop
    app's titles for Claude sessions (those transcripts rarely carry one). Reads only id and title,
    and only from files that changed since the last look."""

    def __init__(self):
        self.seen = {}  # path -> (mtime, size), {session: title}

    def load(self, path, parse):
        try:
            info = path.stat()
            stamp = (info.st_mtime_ns, info.st_size)
            if self.seen.get(path, (None,))[0] != stamp:
                self.seen[path] = (stamp, parse(path.read_text(errors='replace')))
        except (OSError, ValueError):
            pass  # missing, or caught mid-write: keep the last good reading
        return self.seen.get(path, (None, {}))[1]

    @staticmethod
    def codex_index(text):
        names = {}
        for raw in text.splitlines():
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get('thread_name'), str):
                names[row.get('id')] = row['thread_name']  # appended on rename: the last one counts
        return names

    @staticmethod
    def desktop_record(text):
        row = json.loads(text)
        if isinstance(row, dict) and isinstance(row.get('title'), str) and row.get('cliSessionId'):
            return {row['cliSessionId']: row['title']}
        return {}

    def read(self, agent):
        if agent == 'codex':
            return self.load(codex_home() / 'session_index.jsonl', self.codex_index)
        titles = {}
        try:
            paths = list((claude_desktop_home() / 'claude-code-sessions').glob('*/*/local_*.json'))
        except OSError:
            return titles
        for path in paths:
            titles.update(self.load(path, self.desktop_record))
        return titles


def when(line, state):
    """The line's own time, else the last time seen in the file (some lines carry none)."""
    at = timestamp(line.get('timestamp'))
    if at:
        state['last_at'] = at
    return state.get('last_at')


def shown(state):
    """The title on the board: a name someone chose, else the model's, else the app's, else the opening."""
    if state.get('pinned'):
        return state.get('title') or ''
    return state.get('made_title') or state.get('title') or state.get('opening') or ''


def user_turn(state, at, text=''):
    first = state.get('from_start') and not state.get('started')
    state['started'] = True
    state['turn'], state['turned_at'] = 'working', at
    patch = {'state': 'working', 'activity': 'working', 'user_turn': True}
    if state.pop('status', None):
        patch['step'] = ''  # a summary of the turn before
    if state.get('branch'):
        patch['branch'] = state['branch'][:200]
    if first and state.get('title') and titles_enabled():
        patch['goal'] = shown(state)  # start clears the goal; keep a title that came first
    # Untitled so far: go by the first prompt, or the first that is more than a "go on".
    if not (state.get('title') or state.get('made_title')) and len(state.get('opening', '').split()) < 4 and (words := opening(text)):
        patch['goal'] = state['opening'] = words
    return [('start' if first else 'progress', patch, at)]


def waiting(state, at, activity='awaiting input'):
    if state.get('turn') == 'waiting':
        return []
    state['turn'] = 'waiting'
    return [('waiting', {'activity': activity}, at)]


def tool(state, name, at):
    state['turn'] = 'working'
    return [('heartbeat', {'state': 'working', 'activity': tool_activity(name)}, at)]


def claude_line(line, state):
    kind = line.get('type')
    for key, field in (('session', 'sessionId'), ('cwd', 'cwd'), ('branch', 'gitBranch')):
        if isinstance(line.get(field), str) and line[field] and not line.get('isSidechain'):
            state[key] = line[field]
    at = when(line, state)
    if kind == 'ai-title':
        title = masked(str(line.get('aiTitle') or '').strip())[:400]
        if not title or title == state.get('title') or state.get('app_title'):
            return []
        state['title'] = title
        # Claude titles a session once, from its start: a title the model made since describes it better.
        return [('progress', {'goal': title}, at)] if titles_enabled() and state.get('started') and not state.get('made_title') else []
    if line.get('isSidechain') or line.get('isMeta'):
        return []
    message = line.get('message') if isinstance(line.get('message'), dict) else {}
    content = message.get('content')
    blocks = [{'type': 'text', 'text': content}] if isinstance(content, str) else content if isinstance(content, list) else []
    blocks = [b for b in blocks if isinstance(b, dict)]
    if kind == 'user':
        if any(b.get('type') == 'tool_result' for b in blocks):
            return []
        texts = [str(b.get('text') or '') for b in blocks if b.get('type') == 'text']
        if not texts:
            return []
        text = texts[0].lstrip()
        if text.startswith(INTERRUPTED):
            return waiting(state, at, 'interrupted')
        if text.startswith(WRAPPERS):
            return []
        return user_turn(state, at, text)
    if kind == 'assistant':
        tools = [b.get('name') for b in blocks if b.get('type') == 'tool_use']
        if tools:
            return tool(state, tools[-1], at)
        if line.get('isApiErrorMessage'):  # expired login, usage limit: the turn is over, with no end_turn
            return waiting(state, at)
        if message.get('stop_reason') == 'end_turn':
            return waiting(state, at)
        return []
    if kind == 'system' and line.get('subtype') == 'stop_hook_summary':
        return waiting(state, at)
    return []


def codex_line(line, state):
    kind = line.get('type')
    payload = line.get('payload') if isinstance(line.get('payload'), dict) else {}
    at = when(line, state)
    if kind == 'session_meta' and isinstance(payload.get('source'), dict) and 'subagent' in payload['source']:
        state['subagent'] = True  # e.g. Codex's own approval reviewer: a rollout, but not a session of the user's
    if state.get('subagent'):
        return []
    if kind in ('session_meta', 'turn_context'):
        if kind == 'session_meta' and isinstance(payload.get('id'), str) and payload['id']:
            state['session'] = payload['id']
        if isinstance(payload.get('cwd'), str) and payload['cwd']:
            state['cwd'] = payload['cwd']
        git = payload.get('git') if isinstance(payload.get('git'), dict) else {}
        if isinstance(git.get('branch'), str) and git['branch']:
            state['branch'] = git['branch']
        return []
    kind_of = payload.get('type')
    if kind == 'event_msg':
        item = payload.get('item') if isinstance(payload.get('item'), dict) else {}
        if kind_of == 'user_message' or kind_of == 'item_completed' and item.get('type') == 'UserMessage':
            return user_turn(state, at, payload.get('message') or content_text(item.get('content')))
        if kind_of == 'task_complete':
            return waiting(state, at)
        if kind_of == 'turn_aborted':
            return waiting(state, at, 'interrupted')
        return []
    if kind == 'response_item' and kind_of in CODEX_TOOLS:
        return tool(state, payload.get('name') or kind_of, at)
    return []


def pi_home():
    return Path(os.environ.get('PI_CODING_AGENT_DIR') or Path.home() / '.pi/agent')


def pi_line(line, state):
    kind = line.get('type')
    at = when(line, state)
    if kind == 'session':
        for key, field in (('session', 'id'), ('cwd', 'cwd')):
            if isinstance(line.get(field), str) and line[field]:
                state[key] = line[field]
        return []
    if kind == 'session_info':  # named with /name; Pi does not title sessions itself
        title = masked(str(line.get('name') or '').strip())[:400]
        if not title or title == state.get('title'):
            return []
        state['title'], state['pinned'] = title, True  # someone chose it: the model's titles never replace it
        return [('progress', {'goal': title}, at)] if titles_enabled() and state.get('started') else []
    message = line.get('message') if kind == 'message' and isinstance(line.get('message'), dict) else {}
    if message.get('role') == 'user':
        return user_turn(state, at, content_text(message.get('content')))
    if message.get('role') != 'assistant':
        return []
    usage = message.get('usage')
    if isinstance(usage, dict) and state.get('from_start'):  # a total needs the whole file
        fresh, read, written, out = (int(usage.get(k) or 0) for k in ('input', 'cacheRead', 'cacheWrite', 'output'))
        total = state.setdefault('tokens', {'input': 0, 'cached': 0, 'output': 0})
        for key, count in (('input', fresh + read + written), ('cached', read), ('output', out)):
            total[key] += count
    if message.get('stopReason') == 'toolUse':
        content = message.get('content') if isinstance(message.get('content'), list) else []
        names = [b.get('name') for b in content if isinstance(b, dict) and b.get('type') == 'toolCall']
        return tool(state, names[-1] if names else None, at)
    return waiting(state, at, 'interrupted' if message.get('stopReason') == 'aborted' else 'awaiting input')


class Source:
    def __init__(self, agent, files, parse, session_from_path):
        self.agent, self.files, self.parse, self.session_from_path = agent, files, parse, session_from_path


SOURCES = {
    # Depth two only: subagent transcripts live one level further down and are not sessions.
    'claude': Source('claude', lambda: (claude_home() / 'projects').glob('*/*.jsonl'), claude_line,
                     lambda path: path.stem),
    'codex': Source('codex', lambda: (codex_home() / 'sessions').rglob('rollout-*.jsonl'), codex_line,
                    lambda path: path.stem[-36:]),
    'pi': Source('pi', lambda: (pi_home() / 'sessions').glob('*/*.jsonl'), pi_line,
                 lambda path: path.stem.rpartition('_')[2]),
}
