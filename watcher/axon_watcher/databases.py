"""Agents that keep sessions in SQLite instead of a transcript file: Hermes and OpenCode.

Databases are opened read-only and only when their files changed. The queries select ids, roles,
times, finish reasons, tool names, token counts, folders and titles. The start of an untitled Hermes
session's first prompt is read to name it. A Hermes message that shares a file (a `MEDIA:/path` line
in a reply, or `@image:/path` for a picture you sent) is read for those paths alone; other message
text, tool arguments and output never are.

changes() yields (session, line) in order, a line being {'kind': 'user'|'tool'|'end', 'at': seconds}
with 'id' for a user turn, 'name' for a tool, and 'media' listing the paths a Hermes message shared,
keyed by its 'message'. describe() gives what a session row says now.
"""
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3

from . import sources

# How Hermes marks a file in a message: a reply sends one with a MEDIA line, and a picture sent in arrives as @image.
HERMES_SHARED = re.compile(r'^[ \t]*MEDIA:[ \t]*(/[^\n]*?)[ \t`"\']*$', re.M)
HERMES_SENT = re.compile(r'(?:^|\s)@image:(/\S+)')
HERMES_BACKLOG = 2000  # messages looked at on first sight; the staleness check drops the old ones
CHUNK = 5000


def marks(values):
    return ','.join('?' * len(values))


def tables(db):
    return {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def line(entry, state):
    if entry['kind'] == 'user':
        if state.get('turn_id') == entry['id']:
            return []
        state['turn_id'] = entry['id']
        return sources.user_turn(state, entry['at'])
    if entry['kind'] == 'tool':
        return sources.tool(state, entry.get('name'), entry['at'])
    return sources.waiting(state, entry['at'], entry.get('activity') or 'awaiting input')


class Hermes:
    agent = 'hermes'
    # Scheduled jobs run by the hundred and subagents belong to a session already shown.
    SKIP = ('cron', 'subagent')

    @staticmethod
    def paths():
        home = Path(os.environ.get('HERMES_HOME') or Path.home() / '.hermes')
        return [p for p in (home / 'state.db', *home.glob('profiles/*/state.db')) if p.exists()]

    def changes(self, db, cursor, tracked, since):
        newest = db.execute('SELECT COALESCE(MAX(id),0) FROM messages').fetchone()[0]
        if cursor is None or cursor > newest:
            cursor = max(0, newest - HERMES_BACKLOG)
        found, read = [], 0
        for key, session, role, finish, name, has_tools, kind, at, shares in db.execute(
                """SELECT m.id, m.session_id, m.role, m.finish_reason,
                          CASE WHEN json_valid(m.tool_calls) THEN json_extract(m.tool_calls, '$[#-1].function.name') END,
                          COALESCE(m.tool_calls, '') NOT IN ('', '[]', 'null'), m.display_kind, m.timestamp,
                          CASE WHEN instr(m.content, 'MEDIA:') OR instr(m.content, '@image:/') THEN m.content END
                   FROM messages m JOIN sessions s ON s.id=m.session_id
                   WHERE m.id>? AND m.role IN ('user','assistant') AND COALESCE(s.source,'') NOT IN (%s)
                   ORDER BY m.id LIMIT %d""" % (marks(self.SKIP), CHUNK), (cursor, *self.SKIP)):
            cursor, read = key, read + 1
            if role == 'user':
                if kind in (None, '', 'steer'):  # the rest are notices Hermes writes to itself
                    found.append((session, {'kind': 'user', 'id': key, 'at': at, **self.media(key, shares, HERMES_SENT)}))
                continue
            if has_tools:
                entry = {'kind': 'tool', 'name': 'shell' if name == 'terminal' else name, 'at': at}
            else:
                entry = {'kind': 'end', 'at': at, 'activity': 'interrupted' if finish == 'interrupted' else None}
            found.append((session, {**entry, **self.media(key, shares, HERMES_SHARED)}))
        return cursor if read == CHUNK else newest, found

    @staticmethod
    def media(key, text, pattern):
        paths = pattern.findall(text) if text else []
        return {'message': key, 'media': paths} if paths else {}

    def describe(self, db, ids):
        # Hermes keeps titles unique by appending an id; that part says nothing on a board.
        return {row[0]: {'cwd': row[1], 'title': re.sub(r' · [0-9a-f]{8,}$', '', row[2] or ''),
                         'opening': sources.opening(row[9]), 'origin': row[10], 'created': row[3], 'ended': row[4],
                         'tokens': {'input': row[5] + row[6] + row[7], 'cached': row[6], 'output': row[8]}}
                for row in db.execute(
                    """SELECT id, cwd, title, started_at, ended_at, COALESCE(input_tokens,0), COALESCE(cache_read_tokens,0),
                              COALESCE(cache_write_tokens,0), COALESCE(output_tokens,0),
                              CASE WHEN COALESCE(title,'')='' THEN (SELECT substr(content,1,4000) FROM messages m
                                WHERE m.session_id=sessions.id AND m.role='user' AND COALESCE(m.display_kind,'')=''
                                ORDER BY m.id LIMIT 1) END, source
                       FROM sessions WHERE id IN (%s)""" % marks(ids), ids)}


class OpenCode:
    agent = 'opencode'
    UNTITLED = 'New session'

    @staticmethod
    def paths():
        home = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'opencode'
        return [p for p in (home / 'opencode.db',) if p.exists()]

    @staticmethod
    def homes(db, ids=None, since=None):
        """{session: its table}. Two generations of OpenCode can share one database; a session in both is read where it last changed."""
        found = {}
        for table in sorted({'session', 'session_v2'} & tables(db)):
            where, values = ('id IN (%s)' % marks(ids), ids) if ids is not None else ('parent_id IS NULL AND time_updated>=?', (since * 1000,))
            for key, at in db.execute('SELECT id, time_updated FROM %s WHERE %s' % (table, where), values):
                if key not in found or at >= found[key][1]:
                    found[key] = (table, at)
        return {key: table for key, (table, _) in found.items()}

    def changes(self, db, cursor, tracked, since):
        """Rows are rewritten as a turn runs, so read each live session's newest turn instead of following ids."""
        homes = self.homes(db, since=since)
        homes |= self.homes(db, ids=list(set(tracked) | set(homes)))
        found = []
        for session, table in sorted(homes.items()):
            found += [(session, entry) for entry in (self.v2 if table == 'session_v2' else self.v1)(db, session)]
        return None, found

    @staticmethod
    def entry(finish, failed, name, at):
        if failed or finish not in (None, '', 'tool-calls'):
            return {'kind': 'end', 'at': at / 1000}
        return {'kind': 'tool', 'name': name, 'at': at / 1000}

    def v2(self, db, session):
        user = db.execute("""SELECT id, time_created, seq FROM session_message WHERE session_id=? AND type='user'
                             ORDER BY seq DESC LIMIT 1""", (session,)).fetchone()
        if not user:
            return
        yield {'kind': 'user', 'id': user[0], 'at': user[1] / 1000}
        last = db.execute("""SELECT type, json_extract(data,'$.finish'), json_extract(data,'$.error') IS NOT NULL,
                (SELECT json_extract(value,'$.name') FROM json_each(data,'$.content')
                 WHERE json_extract(value,'$.type')='tool' ORDER BY key DESC LIMIT 1), time_updated
            FROM session_message WHERE session_id=? AND seq>? AND type IN ('assistant','idle')
            ORDER BY seq DESC LIMIT 1""", (session, user[2])).fetchone()
        if last:
            yield {'kind': 'end', 'at': last[4] / 1000} if last[0] == 'idle' else self.entry(*last[1:])

    def v1(self, db, session):
        user = db.execute("""SELECT id, time_created FROM message WHERE session_id=? AND json_extract(data,'$.role')='user'
                             ORDER BY time_created DESC, id DESC LIMIT 1""", (session,)).fetchone()
        if not user:
            return
        yield {'kind': 'user', 'id': user[0], 'at': user[1] / 1000}
        last = db.execute("""SELECT json_extract(m.data,'$.finish'), json_extract(m.data,'$.error') IS NOT NULL,
                (SELECT json_extract(p.data,'$.tool') FROM part p WHERE p.message_id=m.id
                 AND json_extract(p.data,'$.type')='tool' ORDER BY p.id DESC LIMIT 1), m.time_updated
            FROM message m WHERE m.session_id=? AND m.time_created>=? AND json_extract(m.data,'$.role')='assistant'
            ORDER BY m.time_created DESC, m.id DESC LIMIT 1""", (session, user[1])).fetchone()
        if last:
            yield self.entry(*last)

    def describe(self, db, ids):
        homes = self.homes(db, ids=list(ids))
        return {row[0]: {'cwd': row[1], 'title': '' if (row[2] or '').startswith(self.UNTITLED) else row[2],
                         'created': row[3] / 1000, 'ended': None,
                         'tokens': {'input': row[4] + row[5] + row[6], 'cached': row[5], 'output': row[7]}}
                for table in sorted(set(homes.values())) for mine in [[i for i in ids if homes.get(i) == table]] for row in db.execute(
                    """SELECT id, directory, title, time_created, COALESCE(tokens_input,0), COALESCE(tokens_cache_read,0),
                              COALESCE(tokens_cache_write,0), COALESCE(tokens_output,0)
                       FROM %s WHERE id IN (%s)""" % (table, marks(mine)), mine)}


DATABASES = {'hermes': Hermes(), 'opencode': OpenCode()}


def stamp(path):
    """Changes whenever the database or its write-ahead log does."""
    out = []
    for name in (str(path), str(path) + '-wal'):
        try:
            info = os.stat(name)
            out.append((info.st_mtime_ns, info.st_size))
        except OSError:
            out.append(None)
    return out


def look(source, path, cursor, tracked, since):
    """(cursor, [(session, line)], {session: description}) from one read-only look."""
    with closing(sqlite3.connect('%s?mode=ro' % Path(path).resolve().as_uri(), uri=True, timeout=1)) as db:
        cursor, found = source.changes(db, cursor, tracked, since)
        ids = sorted({session for session, _ in found} | set(tracked))[:500]
        return cursor, found, source.describe(db, ids) if ids else {}
