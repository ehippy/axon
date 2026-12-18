"""How much a session changed in its git checkout: lines, files, commits and languages.

On unless AXON_WATCH_CHANGES=0. When the watcher first sees a session in a checkout it notes the
time, on this host only. At the end of each turn it counts, from git itself:

- commits made in that checkout since then, from its own record of HEAD (the reflog), so pulled
  and merged work is left out and a session's commits still count after its branch is merged away;
- what those commits changed, plus what is not committed yet (staged, unstaged and new files).

Only numbers and language names leave the host: never a path, a file name or a commit. Lockfiles,
vendored and generated files (also as marked by `linguist-generated` or `linguist-vendored` in
.gitattributes) are left out of the line counts, though an uncommitted one still counts as
uncommitted. Git runs without optional locks, so a count never makes an agent's own commit fail.
"""
import os
from pathlib import Path, PurePosixPath
import subprocess

from axon_reporter import report

TIMEOUT = 3          # seconds per git command; a slow repository is measured next turn instead
UNTRACKED = 300      # new files read for their line count, at most
UNTRACKED_BYTES = 512 << 10
LANGUAGES_SENT = 6

LOCKFILES = {'package-lock.json', 'npm-shrinkwrap.json', 'yarn.lock', 'pnpm-lock.yaml', 'bun.lockb', 'bun.lock',
             'cargo.lock', 'poetry.lock', 'uv.lock', 'pipfile.lock', 'gemfile.lock', 'composer.lock', 'go.sum',
             'podfile.lock', 'package.resolved', 'flake.lock', 'mix.lock', 'pubspec.lock'}
VENDORED = {'node_modules', 'vendor', 'third_party', 'dist', 'build', '.venv', 'venv', '__pycache__', 'target'}
NAMES = {'dockerfile': 'Docker', 'makefile': 'Make', 'justfile': 'Just', 'cmakelists.txt': 'CMake',
         'gemfile': 'Ruby', 'rakefile': 'Ruby', 'jenkinsfile': 'Groovy'}
SUFFIXES = {
    'py': 'Python', 'pyi': 'Python', 'ipynb': 'Jupyter', 'js': 'JavaScript', 'mjs': 'JavaScript', 'cjs': 'JavaScript',
    'jsx': 'JavaScript', 'ts': 'TypeScript', 'tsx': 'TypeScript', 'mts': 'TypeScript', 'cts': 'TypeScript',
    'rs': 'Rust', 'go': 'Go', 'rb': 'Ruby', 'java': 'Java', 'kt': 'Kotlin', 'kts': 'Kotlin', 'swift': 'Swift',
    'm': 'Objective-C', 'mm': 'Objective-C', 'c': 'C', 'h': 'C', 'cc': 'C++', 'cpp': 'C++', 'cxx': 'C++',
    'hpp': 'C++', 'hh': 'C++', 'cs': 'C#', 'fs': 'F#', 'php': 'PHP', 'lua': 'Lua', 'dart': 'Dart', 'ex': 'Elixir',
    'exs': 'Elixir', 'erl': 'Erlang', 'hs': 'Haskell', 'scala': 'Scala', 'clj': 'Clojure', 'zig': 'Zig',
    'nim': 'Nim', 'r': 'R', 'jl': 'Julia', 'pl': 'Perl', 'sh': 'Shell', 'bash': 'Shell', 'zsh': 'Shell',
    'fish': 'Shell', 'ps1': 'PowerShell', 'sql': 'SQL', 'html': 'HTML', 'htm': 'HTML', 'css': 'CSS',
    'scss': 'CSS', 'sass': 'CSS', 'less': 'CSS', 'vue': 'Vue', 'svelte': 'Svelte', 'astro': 'Astro',
    'md': 'Markdown', 'mdx': 'Markdown', 'rst': 'reStructuredText', 'tex': 'TeX', 'json': 'JSON',
    'jsonc': 'JSON', 'yaml': 'YAML', 'yml': 'YAML', 'toml': 'TOML', 'xml': 'XML', 'proto': 'Protobuf',
    'graphql': 'GraphQL', 'gql': 'GraphQL', 'tf': 'Terraform', 'hcl': 'HCL', 'nix': 'Nix', 'svg': 'SVG',
    'gradle': 'Gradle', 'service': 'systemd', 'timer': 'systemd', 'plist': 'Property list', 'ini': 'INI',
    'cfg': 'INI', 'conf': 'Config', 'csv': 'CSV', 'txt': 'Text'}


def enabled():
    return (report.setting('AXON_WATCH_CHANGES') or '1').strip().lower() not in ('0', 'false', 'off', 'no')


def git(cwd, *args, stdin=None):
    """Output of a git command, or None. Never takes the index lock an agent's own commit needs."""
    env = {**os.environ, 'GIT_OPTIONAL_LOCKS': '0', 'LC_ALL': 'C', 'GIT_TERMINAL_PROMPT': '0'}
    try:
        done = subprocess.run(['git', '-C', str(cwd), '-c', 'core.quotepath=off', *args], input=stdin,
                              capture_output=True, text=True, errors='replace', timeout=TIMEOUT, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def root(cwd):
    """The checkout a folder belongs to, or None outside git."""
    if not cwd:
        return None
    found = git(cwd, 'rev-parse', '--show-toplevel')
    return (found.strip() or None) if found else None


def baseline(cwd, now):
    """Where counting starts for a session first seen now: kept on this host, never sent."""
    top = root(cwd)
    return {'root': top, 'since': int(now)} if top else None


def made_here(top, since):
    """Commits this checkout created since then, newest first: `commit` lines in its HEAD reflog."""
    found = git(top, 'reflog', 'show', '--date=unix', '--format=%H %gd %gs', 'HEAD')
    if found is None:
        return []  # no reflog yet, or none kept: only uncommitted work counts
    made = []
    for line in found.splitlines():
        sha, _, rest = line.partition(' ')
        stamp, _, subject = rest.partition(' ')
        at = stamp.rpartition('{')[2].rstrip('}')
        if not at.isdigit() or int(at) < since:
            break
        if subject.startswith(('commit:', 'commit (initial):')) and sha not in made:
            made.append(sha)
    return made


def language(path):
    name = PurePosixPath(path).name.lower()
    if name in NAMES:
        return NAMES[name]
    suffix = name.rpartition('.')[2] if '.' in name.lstrip('.') else ''
    return SUFFIXES.get(suffix, 'Other')


def excluded(paths, top):
    """Paths whose lines should not count: lockfiles, vendored, minified and generated files."""
    out = set()
    for path in paths:
        parts = PurePosixPath(path).parts
        name = parts[-1].lower() if parts else ''
        if name in LOCKFILES or name.endswith(('.min.js', '.min.css', '.map')) or VENDORED & set(parts[:-1]):
            out.add(path)
    rest = [p for p in paths if p not in out]
    if rest:
        found = git(top, 'check-attr', '-z', '--stdin', 'linguist-generated', 'linguist-vendored',
                    stdin='\0'.join(rest) + '\0') or ''
        fields = found.split('\0')
        for i in range(0, len(fields) - 2, 3):
            if fields[i + 2] in ('set', 'true'):
                out.add(fields[i])
    return out


def numstat(text):
    """(path, added, removed) from `--numstat -z` output; binary files count as a file with no lines."""
    rows, fields, i = [], (text or '').split('\0'), 0
    while i < len(fields):
        head = fields[i].lstrip('\n')  # `git show` puts a newline between a commit and its counts
        i += 1
        if not head.strip():
            continue
        added, removed, path = (head.split('\t', 2) + ['', ''])[:3]
        if not path:  # a rename: the two paths follow as their own fields
            path = fields[i + 1] if i + 1 < len(fields) else ''
            i += 2
        if path:
            rows.append((path, int(added) if added.isdigit() else 0, int(removed) if removed.isdigit() else 0))
    return rows


def lines_in(path):
    try:
        if path.stat().st_size > UNTRACKED_BYTES:
            return 0
        data = path.read_bytes()
    except OSError:
        return 0
    if b'\0' in data[:8192]:
        return 0
    return data.count(b'\n') + (1 if data and not data.endswith(b'\n') else 0)


def measure(base, shared=False):
    """Counts since the baseline, or None when the checkout cannot be read right now."""
    top, since = base['root'], base['since']
    if root(top) != top:
        return None
    rows, made = [], made_here(top, since)
    if made:
        shown = git(top, 'show', '--no-renames', '--format=%x01', '--numstat', '-z', *made)
        if shown is None:
            return None
        rows = [row for chunk in shown.split('\x01')[1:] for row in numstat(chunk)]
    if git(top, 'rev-parse', '--verify', '-q', 'HEAD'):
        staged = git(top, 'diff', '--no-renames', '--numstat', '-z', 'HEAD')
    else:  # nothing committed yet: everything staged is new
        staged = git(top, 'diff', '--cached', '--no-renames', '--numstat', '-z')
    if staged is None:
        return None
    pending = numstat(staged)
    untracked = [p for p in (git(top, 'ls-files', '-z', '--others', '--exclude-standard') or '').split('\0') if p]
    pending += [(p, lines_in(Path(top) / p) if n < UNTRACKED else 0, 0) for n, p in enumerate(untracked)]
    skip = excluded({p for p, _, _ in rows + pending}, top)
    added = removed = 0
    files, languages = set(), {}
    for path, plus, minus in rows + pending:
        if path in skip:
            continue
        added, removed = added + plus, removed + minus
        files.add(path)
        name = language(path)
        languages[name] = languages.get(name, 0) + plus + minus
    ranked = sorted(((n, c) for n, c in languages.items() if c), key=lambda x: (-x[1], x[0]))[:LANGUAGES_SENT]
    result = {'added': added, 'removed': removed, 'files': len(files), 'commits': len(made),
              'uncommitted': len({p for p, _, _ in pending}), 'languages': dict(ranked)}
    if shared:
        result['shared'] = True
    return result
