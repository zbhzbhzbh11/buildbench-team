"""Stable, content-addressed observations. This module never executes evidence."""
import hashlib
import json
import os
import pathlib
import re
import tempfile

from .identity import canonical, is_sha


def strict_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate_json_key:'+key)
            result[key] = value
        return result
    def constant(value):
        raise ValueError('nonfinite_json:'+value)
    return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=pairs, parse_constant=constant)


def atomic_write(path, raw, immutable=False):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if immutable and path.exists():
        if path.read_bytes() != raw:
            raise ValueError('immutable_output_conflict:'+str(path))
        return
    fd, name = tempfile.mkstemp(prefix='.bb-results-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def file_signature(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


class Snapshot:
    def __init__(self, root, *, base=None, frozen_files=None,forbidden_input_paths=()):
        self.root = pathlib.Path(root).resolve()
        self.base = pathlib.Path(base or pathlib.Path.cwd()).resolve()
        self.files = {} if frozen_files is None else dict(frozen_files)
        self.offline = frozen_files is not None
        self.issues = []
        self._seen = {}
        self._cache = {}
        self.unresolved_inputs = []
        self.forbidden_input_paths={pathlib.Path(p).resolve() for p in forbidden_input_paths}

    def issue(self, code, path=None, **details):
        row = {'code': code, **details}
        if path is not None:
            row['path'] = str(path)
        if row not in self.issues:
            self.issues.append(row)

    def resolve(self, path):
        p = pathlib.Path(path)
        if not p.is_absolute():
            p = self.base/p
        return p.absolute()

    def read(self, ref):
        if not isinstance(ref, dict) or not isinstance(ref.get('path'), str) or not ref['path']:
            self.issue('evidence_reference_required')
            return None
        p = self.resolve(ref['path'])
        if not self.offline and p.resolve() in self.forbidden_input_paths:
            raise ValueError('input_overlaps_output:'+str(p))
        if not self.offline and p.resolve().is_relative_to(self.root):
            raise ValueError('input_overlaps_store:'+str(p))
        key = str(p)
        expected = ref.get('sha256')
        if expected is not None and not is_sha(expected):
            self.issue('invalid_evidence_sha256', key)
            return None
        if self.offline:
            entry = self.files.get(key)
            if not entry or entry.get('status') != 'stable':
                self.issue('snapshot_evidence_unavailable', key)
                return None
            if expected is not None and entry['sha256'] != expected:
                self.issue('hash_mismatch', key, expected=expected, actual=entry['sha256'])
                return None
            try:
                raw = (self.root/'objects'/entry['sha256']).read_bytes()
            except OSError:
                self.issue('snapshot_object_missing', key)
                return None
            if hashlib.sha256(raw).hexdigest() != entry['sha256']:
                self.issue('snapshot_object_corrupt', key)
                return None
            return raw
        # No discovery or recursive traversal: only explicitly referenced evidence.
        if re.search(r'(^\.env$|\.key$|api[-_]?key|credential|secret|model[-_]?ledger|budget[-_]?ledger)', p.name, re.I):
            self.issue('sensitive_file_not_evidence', key)
            return None
        try:
            if p.is_symlink() or not p.is_file():
                raise OSError('not_regular_file')
            before = file_signature(p.stat())
            cached = self._cache.get(key)
            raw = cached if cached is not None and self._seen.get(key, (None,None))[0] == before else p.read_bytes()
            after = file_signature(p.stat())
            if before != after or len(raw) != after[2]:
                self.files[key] = {'status': 'pending'}
                self.issue('changed_during_snapshot', key)
                return None
        except OSError:
            self.files[key] = {'status': 'missing'}
            self.issue('evidence_missing_or_unreadable', key)
            return None
        sha = hashlib.sha256(raw).hexdigest()
        atomic_write(self.root/'objects'/sha, raw, immutable=True)
        previous = self._seen.get(key)
        if previous and previous != (after, sha):
            self.files[key] = {'status': 'pending', 'sha256': sha}
            self.issue('changed_during_snapshot', key)
            return None
        self._seen[key] = (after, sha)
        self._cache[key] = raw
        self.files[key] = {'status': 'stable', 'sha256': sha, 'bytes': len(raw)}
        if expected is not None and expected != sha:
            self.issue('hash_mismatch', key, expected=expected, actual=sha)
            return None
        return raw

    def json(self, ref):
        raw = self.read(ref)
        if raw is None:
            return None
        try:
            return strict_json(raw)
        except (ValueError, UnicodeError) as exc:
            self.issue('incomplete_or_invalid_json', self.resolve(ref['path']), detail=str(exc))
            return None

    def verify(self, refs):
        if not isinstance(refs, list) or not refs:
            return False
        if not all(isinstance(r,dict) and is_sha(r.get('sha256')) for r in refs):
            self.issue('explicit_evidence_sha256_required')
            return False
        return all([self.read(ref) is not None for ref in refs])

    def finish(self):
        if self.offline:
            return True
        ok = True
        for key, (signature, sha) in list(self._seen.items()):
            try:
                p = pathlib.Path(key)
                if file_signature(p.stat()) == signature and hashlib.sha256(p.read_bytes()).hexdigest() == sha and file_signature(p.stat()) == signature:
                    continue
            except OSError:
                pass
            self.files[key]['status'] = 'pending'
            self.issue('changed_during_snapshot', key)
            ok = False
        return ok

    def save(self, value):
        raw = canonical(value)
        sha = hashlib.sha256(raw).hexdigest()
        atomic_write(self.root/'snapshots'/(sha+'.json'), raw, immutable=True)
        return sha
