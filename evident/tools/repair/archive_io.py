"""Publish complete extraction and verify a replacement archive before commit."""
import hashlib
import copy
import json
import os
import shutil
import stat
import tarfile
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from tools.repair.edit_guard import is_test_path, review_change


def io_path(path: Path) -> str:
    value = str(path.absolute())
    if os.name == 'nt' and not value.startswith('\\\\?\\'):
        return '\\\\?\\UNC\\' + value[2:] if value.startswith('\\\\') else '\\\\?\\' + value
    return value


def digest_file(path: Path) -> str:
    with open(io_path(path), 'rb') as stream:
        return digest_stream(stream)


def digest_stream(stream) -> str:
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b''):
        digest.update(block)
    return digest.hexdigest()


def save_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}-{uuid.uuid4().hex}.tmp')
    try:
        with open(io_path(temporary), 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
        os.replace(io_path(temporary), io_path(path))
    finally:
        if temporary.exists():
            temporary.unlink()


def _safe_members(members: list[dict]) -> None:
    seen = set()
    for member in members:
        raw = member['name']
        entry = PurePosixPath(raw)
        if '\\' in raw or ':' in raw or entry.is_absolute() or '..' in entry.parts or member['kind'] not in {'file', 'dir'}:
            raise ValueError(f'Unsafe archive member: {raw}')
        key = entry.as_posix().rstrip('/')
        if os.name == 'nt':
            key = key.casefold()
        if key in seen:
            raise ValueError(f'Duplicate archive member: {raw}')
        seen.add(key)


def tree_files(root: Path) -> dict[str, Path]:
    scan_root = Path(io_path(root))
    files = {}
    for path in scan_root.rglob('*'):
        if path.is_symlink():
            raise ValueError('Symlink in extracted source')
        if path.is_file():
            files[path.relative_to(scan_root).as_posix()] = path
    return files


def extract_checked(archive: Path, extracted: Path, state: Path, mode: str | None) -> None:
    if extracted.exists() or extracted.is_symlink() or state.exists():
        raise ValueError('Extracted directory or extraction state already exists; use a fresh workspace')
    staging = extracted.with_name(f'.extract-{uuid.uuid4().hex[:12]}')
    initial_hash = digest_file(archive)
    try:
        with (tarfile.open(io_path(archive), mode) if mode else zipfile.ZipFile(io_path(archive))) as reader:
            if mode:
                entries = reader.getmembers()
                members = [{'name': e.name, 'kind': 'file' if e.isfile() else 'dir' if e.isdir() else 'unsupported',
                            'mode': e.mode, 'uid': e.uid, 'gid': e.gid, 'mtime': e.mtime,
                            'uname': e.uname, 'gname': e.gname} for e in entries]
            else:
                entries = reader.infolist()
                members = [{'name': e.filename, 'kind': 'dir' if e.is_dir() else 'unsupported' if stat.S_ISLNK(e.external_attr >> 16) else 'file',
                            'external_attr': e.external_attr, 'date_time': e.date_time} for e in entries]
            _safe_members(members)
            staging.mkdir()
            if mode and os.name == 'nt':
                # Tar's directory-attribute pass does not normalize '/' for \\?\ paths.
                # Keep reader entries unchanged for manifest checks and extractfile().
                native_members = []
                for entry in entries:
                    native = copy.copy(entry)
                    native.name = native.name.replace('/', os.sep)
                    native_members.append(native)
                reader.extractall(io_path(staging), members=native_members)
            else:
                reader.extractall(io_path(staging))
            files = tree_files(staging)
            expected_files = {PurePosixPath(m['name']).as_posix() for m in members if m['kind'] == 'file'}
            if set(files) != expected_files:
                raise ValueError('Extracted member set differs from archive')
            protected = {}
            for entry, member in zip(entries, members):
                if member['kind'] != 'file':
                    continue
                name = PurePosixPath(member['name']).as_posix()
                with (reader.extractfile(entry) if mode else reader.open(entry)) as stream:
                    expected_hash = digest_stream(stream)
                if digest_file(files[name]) != expected_hash:
                    raise ValueError(f'Extracted content mismatch: {name}')
                if is_test_path(name) or Path(name).suffix in {'.spec', '.patch'} or Path(name).name in {'setup.py', 'setup.cfg', 'pyproject.toml', 'tox.ini'} or Path(name).name.startswith('requirements'):
                    protected[name] = {'sha256': expected_hash}
                    if files[name].stat().st_size <= 2 * 1024 * 1024:
                        try:
                            protected[name]['text'] = files[name].read_text(encoding='utf-8')
                        except UnicodeError:
                            pass
            if digest_file(archive) != initial_hash:
                raise ValueError('Source archive changed during extraction')
        save_json(state, {'archive': archive.name, 'sha256': initial_hash, 'members': members,
                          'files': sorted(files), 'protected': protected})
        os.replace(io_path(staging), io_path(extracted))
    except Exception:
        state.unlink(missing_ok=True)
        if staging.exists():
            shutil.rmtree(io_path(staging))
        raise


def repack_checked(archive: Path, extracted: Path, state: Path, mode: str | None) -> None:
    if not state.is_file():
        raise ValueError('Error: extraction was not completed and verified')
    manifest = json.loads(state.read_text(encoding='utf-8'))
    if manifest['archive'] != archive.name or manifest['sha256'] != digest_file(archive):
        raise ValueError('Source archive changed since extraction')
    files = tree_files(extracted)
    if sorted(files) != manifest['files']:
        raise ValueError('Extracted source contains missing or added files')
    for name, original in manifest['protected'].items():
        if digest_file(files[name]) != original['sha256']:
            if 'text' not in original:
                raise ValueError('review_required: protected file changed and cannot be inspected')
            review_change(name, original['text'], files[name].read_text(encoding='utf-8'))
    temporary = archive.with_name(f'.{archive.name}-{uuid.uuid4().hex}.tmp')
    try:
        with (tarfile.open(io_path(temporary), mode.replace('r', 'w')) if mode else zipfile.ZipFile(io_path(temporary), 'w', zipfile.ZIP_DEFLATED)) as writer:
            for member in manifest['members']:
                name = member['name']
                path = Path(io_path(extracted)) / PurePosixPath(name)
                if mode:
                    info = tarfile.TarInfo(name)
                    for key in ('mode', 'uid', 'gid', 'mtime', 'uname', 'gname'):
                        setattr(info, key, member[key])
                    info.type = tarfile.DIRTYPE if member['kind'] == 'dir' else tarfile.REGTYPE
                    if member['kind'] == 'file':
                        info.size = path.stat().st_size
                        with path.open('rb') as stream:
                            writer.addfile(info, stream)
                    else:
                        writer.addfile(info)
                else:
                    info = zipfile.ZipInfo(name, tuple(member['date_time']))
                    info.external_attr = member['external_attr']
                    info.compress_type = zipfile.ZIP_DEFLATED
                    if member['kind'] == 'dir':
                        writer.writestr(info, b'')
                    else:
                        with writer.open(info, 'w') as output, path.open('rb') as source:
                            shutil.copyfileobj(source, output)
        with (tarfile.open(io_path(temporary), mode) if mode else zipfile.ZipFile(io_path(temporary))) as reader:
            names = reader.getnames() if mode else reader.namelist()
            if names != [m['name'] for m in manifest['members']]:
                raise ValueError('Repacked member set differs')
            for member in manifest['members']:
                if member['kind'] == 'file':
                    with (reader.extractfile(member['name']) if mode else reader.open(member['name'])) as stream:
                        if digest_stream(stream) != digest_file(files[PurePosixPath(member['name']).as_posix()]):
                            raise ValueError(f'Repacked content mismatch: {member["name"]}')
        os.replace(io_path(temporary), io_path(archive))
    finally:
        if temporary.exists():
            temporary.unlink()
    # A cleanup error keeps the completion marker, preventing an accidental second commit.
    shutil.rmtree(io_path(extracted))
    state.unlink()
