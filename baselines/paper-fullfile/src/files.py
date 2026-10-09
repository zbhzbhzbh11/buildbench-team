"""Bounded, hash-addressed file feedback for the full-file baseline.

The controller owns complete-read and version preconditions. This module owns
path safety, conservative change guards, and atomic existing-file replacement.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import stat
import tempfile
from collections import Counter
from pathlib import Path

MAX_FILE = 1024 * 1024
MAX_READ_CHARS = 4096
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 200
MAX_DIFF_CHARS = 24000
FORBIDDEN = {'.git', '.env', '.ssh', '.venv', '.pc', '__pycache__', 'node_modules'}
SECRET_NAMES = {'id_rsa', 'id_ed25519', '.netrc', 'credentials', 'secrets.json'}
SECRET_SUFFIXES = ('.pem', '.key', '.p12', '.pfx')
TEST_PARTS = {'tests', 'testing', '.github'}
METADATA_NAMES = {'case.json', 'task.json', 'manifest.json', 'agent-result.json', 'build-result.json'}
ARCHIVE_SUFFIXES = {'.log', '.dsc', '.patch', '.diff', '.zip', '.gz', '.xz'}


def protected(name: str) -> bool:
    lower = name.lower()
    return (lower in FORBIDDEN or lower in SECRET_NAMES or lower.startswith('.env')
            or lower.endswith(SECRET_SUFFIXES))


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _link(info: os.stat_result) -> bool:
    # Junctions and other Windows reparse points must not become implicit roots.
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, 'st_file_attributes', 0)
                    & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)))


def _page(offset: int, limit: int, maximum: int) -> None:
    if type(offset) is not int or offset < 0:
        raise ValueError('invalid_offset')
    if type(limit) is not int or not 1 <= limit <= maximum:
        raise ValueError('page_limit_exceeded')


def _stamp(info: os.stat_result) -> tuple:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink


def _open_regular(path: Path):
    before = path.lstat()
    if _link(before):
        raise ValueError('symlink_path')
    if not stat.S_ISREG(before.st_mode):
        raise ValueError('not_regular_file')
    if before.st_nlink != 1:
        raise ValueError('hardlinked_file')
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(path, flags)
    try:
        opened = os.fstat(fd)
        if _stamp(opened) != _stamp(before):
            raise ValueError('file_changed_during_read')
        return os.fdopen(fd, 'rb'), before
    except BaseException:
        os.close(fd)
        raise


def _bytes(path: Path) -> tuple[bytes, os.stat_result]:
    stream, before = _open_regular(path)
    with stream:
        if before.st_size > MAX_FILE:
            raise ValueError('file_too_large')
        data = stream.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise ValueError('file_too_large')
        if _stamp(os.fstat(stream.fileno())) != _stamp(before):
            raise ValueError('file_changed_during_read')
    return data, before


def _text(data: bytes) -> str:
    if b'\0' in data:
        raise ValueError('binary_file')
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ValueError('non_utf8_file') from exc


def _digest_file(path: Path) -> str:
    stream, before = _open_regular(path)
    digest = hashlib.sha256()
    with stream:
        for chunk in iter(lambda: stream.read(65536), b''):
            digest.update(chunk)
        if _stamp(os.fstat(stream.fileno())) != _stamp(before):
            raise ValueError('file_changed_during_read')
    return digest.hexdigest()


def _references(text: str, *, docs: bool = False) -> Counter:
    """Trace concrete asset paths, without classifying words by substrings."""
    references = Counter()
    for raw_token in re.findall(r'[A-Za-z0-9_.*?+-]+(?:/[A-Za-z0-9_.*?+-]*)*', text):
        has_separator = '/' in raw_token
        token = raw_token.lower().removeprefix('./').rstrip('/')
        parts = token.split('/')
        if docs:
            relevant = any(part in {'doc', 'docs', 'documentation'} for part in parts) and has_separator
            relevant = relevant or token.endswith(('.md', '.rst', '.html')) or token.startswith(('readme', 'changelog'))
        else:
            relevant = any(part in {'tests', 'testing'} for part in parts) and has_separator
            relevant = relevant or any(part.startswith('test_') for part in parts)
            relevant = relevant or token in {'dh_auto_test', 'ctest'}
        if relevant:
            references[token] += 1
    return references


def _change_guards(relative: str, before: str, after: str) -> None:
    for pattern in (r'\|\|\s*(?:true|:)', r'\b(?:nocheck|skip_tests|skiptests|disable-tests)\b',
                    r'\b(?:exit\s+0|set\s+\+e)\b', r'\b(?:pytest\.skip|unittest\.skip)\b'):
        if len(re.findall(pattern, after, re.I)) > len(re.findall(pattern, before, re.I)):
            raise ValueError('possible_test_or_build_bypass')
    normalized_before = re.sub(r'\\\r?\n', ' ', before)
    normalized_after = re.sub(r'\\\r?\n', ' ', after)
    weak_check = r'\bdh_makeshlibs\b[^\n;&|]*?-c\s*0\b'
    if len(re.findall(weak_check, normalized_after, re.I)) > len(re.findall(weak_check, normalized_before, re.I)):
        raise ValueError('possible_test_or_build_bypass')
    for docs in (False, True):
        old_refs, new_refs = _references(before, docs=docs), _references(after, docs=docs)
        if old_refs - new_refs:
            raise ValueError('semantic_review_required')
    parts = relative.lower().split('/')
    is_doc = any(part in {'doc', 'docs', 'documentation'} for part in parts[:-1]) or Path(relative).suffix.lower() in {'.md', '.rst', '.docs'}
    if is_doc and before.strip() and not after.strip():
        raise ValueError('semantic_review_required')


class Files:
    def __init__(self, root: Path):
        self.root = root.resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError('missing_repo')

    def path(self, relative: str, existing: bool = True) -> Path:
        if (not isinstance(relative, str) or not relative or len(relative) > 512
                or '\\' in relative or ':' in relative):
            raise ValueError('invalid_path')
        parts = relative.split('/')
        if any(part in ('', '.', '..') or protected(part) or part.endswith((' ', '.'))
               or any(ord(char) < 32 for char in part) for part in parts):
            raise ValueError('invalid_path')
        current = self.root
        for part in parts:
            current /= part
            try:
                if _link(current.lstat()):
                    raise ValueError('symlink_path')
            except FileNotFoundError:
                pass
        target = self.root.joinpath(*parts)
        if not target.resolve(strict=False).is_relative_to(self.root):
            raise ValueError('path_escape')
        if existing:
            try:
                info = target.lstat()
            except FileNotFoundError as exc:
                raise ValueError('missing_file') from exc
            if not stat.S_ISREG(info.st_mode):
                raise ValueError('missing_file')
        return target

    def _entries(self, base: Path) -> dict:
        entries = {}
        for parent, dirs, names in os.walk(base, followlinks=False):
            kept_dirs = []
            for name in sorted(dirs):
                if protected(name):
                    continue
                path = Path(parent) / name
                if _link(path.lstat()):
                    rel = path.relative_to(self.root).as_posix()
                    entries[rel] = ('symlink', sha(b'symlink'))
                else:
                    kept_dirs.append(name)
            dirs[:] = kept_dirs
            for name in sorted(names):
                if protected(name):
                    continue
                path = Path(parent) / name
                rel = path.relative_to(self.root).as_posix()
                info = path.lstat()
                if _link(info):
                    entries[rel] = ('symlink', sha(b'symlink'))
                elif stat.S_ISREG(info.st_mode):
                    if info.st_nlink != 1:
                        entries[rel] = ('hardlink', sha(b'hardlinked_file'))
                    else:
                        entries[rel] = ('file', _digest_file(path))
        return dict(sorted(entries.items()))

    def _directory(self, prefix: str) -> Path:
        if not isinstance(prefix, str):
            raise ValueError('invalid_path')
        base = self.path(prefix, False) if prefix else self.root
        if not base.is_dir():
            raise ValueError('missing_directory')
        return base

    @staticmethod
    def _directory_hash(entries: dict) -> str:
        return sha(json.dumps(entries, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))

    def list(self, prefix: str = '', offset: int = 0, limit: int = DEFAULT_LIST_LIMIT) -> dict:
        _page(offset, limit, MAX_LIST_LIMIT)
        entries = self._entries(self._directory(prefix))
        total = len(entries)
        if offset > total:
            raise ValueError('invalid_offset')
        end = min(total, offset + limit)
        return {'prefix': prefix, 'paths': [{'path': path, 'kind': kind}
                                         for path, (kind, _) in list(entries.items())[offset:end]],
                'total': total, 'offset': offset, 'end': end, 'unit': 'entries',
                'complete': end == total, 'next_offset': end if end < total else None,
                'truncated': end < total, 'state_sha256': self._directory_hash(entries)}

    def read(self, relative: str, offset: int = 0, limit: int = MAX_READ_CHARS) -> dict:
        _page(offset, limit, MAX_READ_CHARS)
        data, _ = _bytes(self.path(relative))
        content = _text(data)
        total = len(content)
        if offset > total:
            raise ValueError('invalid_offset')
        end = min(total, offset + limit)
        return {'path': relative, 'sha256': sha(data), 'content': content[offset:end],
                'total_bytes': len(data), 'total_chars': total, 'offset': offset, 'end': end,
                'unit': 'unicode_code_points', 'complete': end == total,
                'next_offset': end if end < total else None}

    def write(self, relative: str, content: str, *, expected_sha256: str | None = None,
              before_replace=None) -> dict:
        if not isinstance(content, str):
            raise ValueError('invalid_content')
        try:
            data = content.encode('utf-8')
        except UnicodeEncodeError as exc:
            raise ValueError('invalid_content') from exc
        if len(data) > MAX_FILE or b'\0' in data:
            raise ValueError('file_too_large_or_binary')
        path = self.path(relative, False)
        parts = relative.lower().split('/')
        if any(part in TEST_PARTS or part.startswith('test_') for part in parts):
            raise ValueError('test_files_are_read_only')
        if path.name.lower() in METADATA_NAMES or path.suffix.lower() in ARCHIVE_SUFFIXES:
            raise ValueError('metadata_or_archive_read_only')
        if not path.exists():
            raise ValueError('new_files_not_supported')
        old, before = _bytes(path)
        if expected_sha256 is not None and sha(old) != expected_sha256:
            raise ValueError('file_version_changed')
        old_text = _text(old)
        _change_guards(relative, old_text, content)
        changed = old != data
        diff = ''.join(difflib.unified_diff(old_text.splitlines(True), content.splitlines(True),
                                            fromfile='a/' + relative, tofile='b/' + relative)) if changed else ''
        diff_complete = len(diff) <= MAX_DIFF_CHARS
        result = {'path': relative, 'changed': changed, 'before_sha256': sha(old), 'sha256': sha(data),
                  'total_bytes': len(data), 'total_chars': len(content), 'complete': True,
                  'diff': diff if diff_complete else None, 'diff_complete': diff_complete,
                  'diff_omitted': not diff_complete, 'diff_chars': len(diff), 'diff_bytes': len(diff.encode('utf-8'))}
        if not changed:
            return result
        fd, temporary = tempfile.mkstemp(prefix='.fullfile-', dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, stat.S_IMODE(before.st_mode))
            current = self.path(relative)
            actual, latest = _bytes(current)
            if _stamp(latest) != _stamp(before) or actual != old:
                raise ValueError('file_changed_before_write')
            if before_replace is not None:
                before_replace()
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return result

    def state(self, action: dict) -> str:
        """Hash only the action's relevant file/directory, including stable errors."""
        name = action.get('action') if isinstance(action, dict) else None
        locator = action.get('prefix', '') if name == 'list_files' else action.get('path') if isinstance(action, dict) else None
        try:
            if name == 'list_files':
                return self._directory_hash(self._entries(self._directory(locator)))
            if name in {'read_file', 'write_file'}:
                return _digest_file(self.path(locator))
            raise ValueError('unknown_action')
        except (ValueError, OSError, TypeError) as exc:
            error = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            stable = {'action': name, 'path': locator, 'error': error}
            return sha(json.dumps(stable, sort_keys=True, ensure_ascii=False, default=str).encode('utf-8'))

    def snapshot(self) -> dict:
        """Net-tree hash inventory; never inspect a link target or protected name."""
        return {path: digest for path, (_, digest) in self._entries(self.root).items()}
