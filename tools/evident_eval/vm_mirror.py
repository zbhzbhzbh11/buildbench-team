"""Verify downloaded guest workspaces and preserve proven POSIX inventories.

The sidecar lives beside each source root. Every inventory read verifies the
original guest receipt and actual file bytes; native Windows modes are ignored.
This module performs no network, model, source export, or build operations.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat


SIDECAR = '.vm-posix-inventories.json'
INVENTORIES = {'original_inventory': 'original-source', 'candidate_inventory': 'work/repo',
               'roundtrip_inventory': 'output/agent-delivery/roundtrip'}


def need(condition, error):
    if not condition:
        raise ValueError(error)


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def normal(path):
    path = Path(path).absolute()
    need('..' not in path.parts, 'mirror_absolute_path_required')
    for item in (path, *path.parents):
        if item.exists() or item.is_symlink():
            info = item.lstat()
            need(not stat.S_ISLNK(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400,
                 'mirror_root_symlink_refused')
    return path


def relative(name):
    need(isinstance(name, str) and name and '\\' not in name and ':' not in name and '\x00' not in name,
         'mirror_relative_path_invalid')
    need(not PurePosixPath(name).is_absolute() and all(p not in ('', '.', '..') for p in name.split('/')),
         'mirror_path_traversal')
    return name


def canonical(value):
    need(isinstance(value, dict), 'mirror_inventory_required')
    result = {}
    for name, row in value.items():
        relative(name)
        need(not any(p in ('.git', '.pc') for p in PurePosixPath(name).parts), 'mirror_ignored_inventory_member')
        need(isinstance(row, dict), 'mirror_inventory_row_invalid')
        if 'link' in row:
            need(set(row) == {'link'} and isinstance(row['link'], str) and row['link']
                 and '\x00' not in row['link'], 'mirror_inventory_link_invalid')
        else:
            need(set(row) == {'sha256', 'executable'} and isinstance(row.get('sha256'), str)
                 and re.fullmatch('[0-9a-f]{64}', row['sha256'])
                 and type(row.get('executable')) is bool, 'mirror_inventory_file_invalid')
        result[name] = dict(row)
    return result


def receipt_evidence(ref):
    need(isinstance(ref, dict) and isinstance(ref.get('sha256'), str), 'mirror_receipt_ref_required')
    path = normal(ref['path'])
    need(path.is_file() and sha(path) == ref['sha256'], 'mirror_guest_receipt_changed')
    raw = path.read_bytes()
    need(hashlib.sha256(raw).hexdigest() == ref['sha256'], 'mirror_guest_receipt_changed')
    value = json.loads(raw.decode('utf-8-sig'))
    need(value.get('schema') == 'evident-vm-agent-receipt-v1', 'mirror_guest_receipt_schema_invalid')
    return value


def _proof(inventory, evidence_ref):
    inventory = canonical(inventory); receipt = receipt_evidence(evidence_ref)
    chosen = evidence_ref.get('inventory_key')
    keys = [chosen] if chosen is not None else list(INVENTORIES)
    matches = [key for key in keys if key in INVENTORIES and key in receipt
               and canonical(receipt[key]) == inventory]
    need(bool(matches), 'mirror_inventory_not_in_guest_receipt')
    return inventory, {'path': str(normal(evidence_ref['path'])), 'sha256': evidence_ref['sha256'],
                       'inventory_key': matches[0]}


def _native_inventory(root):
    result = {}
    for path in sorted(root.rglob('*')):
        name = path.relative_to(root)
        if any(part in ('.git', '.pc') for part in name.parts):
            continue
        if path.is_symlink(): result[name.as_posix()] = {'link': os.readlink(path)}
        elif path.is_file(): result[name.as_posix()] = {'sha256': sha(path), 'executable': bool(path.stat().st_mode & 0o111)}
        elif not path.is_dir(): raise ValueError('mirror_source_special_file')
    return result


def _verify_content(actual, expected):
    need(set(actual) == set(expected), 'mirror_source_inventory_changed')
    for name, wanted in expected.items():
        current = actual[name]
        if 'link' in wanted:
            need(current == wanted, 'mirror_source_link_changed')
        else:
            need(current.get('sha256') == wanted['sha256'] and 'link' not in current,
                 'mirror_source_bytes_changed')


def _entry(root):
    path = normal(root.parent/SIDECAR)
    if not path.exists():
        return None
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    need(value.get('schema') == 'evident-posix-inventories-v1' and isinstance(value.get('roots'), dict),
         'mirror_sidecar_invalid')
    entry = value['roots'].get(root.name)
    if entry is None:
        return None
    need(entry.get('root') == str(root), 'mirror_sidecar_root_changed')
    inventory, proof = _proof(entry['inventory'], entry['evidence'])
    need(proof == entry['evidence'], 'mirror_sidecar_proof_changed')
    return {'inventory': inventory, 'evidence': proof}


def apply_posix_inventory(root, native):
    """source.inventory hook: hashes remain local, modes come from raw proof."""
    root = normal(root)
    entry = _entry(root)
    if entry is None:
        return native
    _verify_content(native, entry['inventory'])
    return entry['inventory']


def bind_posix_inventory(root, inventory, evidence_ref):
    root = normal(root)
    need(root.is_dir(), 'mirror_source_root_missing')
    inventory, proof = _proof(inventory, evidence_ref)
    _verify_content(_native_inventory(root), inventory)
    sidecar = normal(root.parent/SIDECAR)
    if sidecar.exists():
        value = json.loads(sidecar.read_text(encoding='utf-8-sig'))
        need(value.get('schema') == 'evident-posix-inventories-v1' and isinstance(value.get('roots'), dict),
             'mirror_sidecar_invalid')
    else:
        value = {'schema': 'evident-posix-inventories-v1', 'roots': {}}
    value['roots'][root.name] = {'root': str(root), 'inventory': inventory, 'evidence': proof}
    from .source import save
    save(sidecar, value)
    return proof


def copy_posix_inventory(source, destination):
    """Call after a verified byte copy; no source payload is edited."""
    source = normal(source); destination = normal(destination)
    entry = _entry(source)
    if entry is None:
        return False
    _verify_content(_native_inventory(source), entry['inventory'])
    bind_posix_inventory(destination, entry['inventory'], entry['evidence'])
    return True


def mode_changes(original, candidate):
    """Explicit supplemental mode replay for filesystems without POSIX modes."""
    changes = []
    for name in sorted(original.keys() | candidate.keys()):
        before, after = original.get(name), candidate.get(name)
        old = None if before is None or 'link' in before else before['executable']
        new = None if after is None or 'link' in after else after['executable']
        if old != new:
            changes.append({'path': name, 'before_executable': old, 'after_executable': new})
    return changes


def import_workspace(evidence_ref, downloaded_job, *, expected_request_sha256=None):
    """Verify an already downloaded job before deriving any host JSON copies.

    Receipt modes are the canonical transport proof on Windows. Source mode
    flags are additionally cross-checked against every embedded inventory.
    """
    job = normal(downloaded_job); receipt = receipt_evidence(evidence_ref)
    if expected_request_sha256 is not None:
        need(receipt.get('request_sha256') == expected_request_sha256, 'mirror_request_binding_changed')
    files = {}
    for row in receipt.get('files', []):
        name = relative(row['path']); path = job/name
        need(name not in files and type(row.get('mode')) is int and 0 <= row['mode'] <= 0o7777,
             'mirror_receipt_file_invalid')
        normal(path.parent)
        if 'link' in row:
            need(path.is_symlink() and os.readlink(path) == row['link'], 'mirror_download_link_changed')
        else:
            normal(path)
            need(path.is_file() and path.stat().st_size == row['bytes'] and sha(path) == row['sha256'],
                 'mirror_download_file_changed')
        files[name] = row
    ws = normal(job/'workspace')
    actual_workspace = {path.relative_to(job).as_posix() for path in ws.rglob('*')
                        if (path.is_file() or path.is_symlink()) and path.name != SIDECAR}
    expected_workspace = {name for name in files if name.startswith('workspace/')}
    need(actual_workspace == expected_workspace, 'mirror_unlisted_workspace_file')
    for key, suffix in INVENTORIES.items():
        if key not in receipt:
            if key == 'roundtrip_inventory': continue
            raise ValueError('mirror_required_inventory_missing')
        inventory = canonical(receipt[key])
        for name, row in inventory.items():
            frozen = files.get('workspace/'+suffix+'/'+name)
            need(frozen is not None, 'mirror_source_file_not_in_receipt')
            if 'link' in row:
                need(frozen.get('link') == row['link'], 'mirror_source_link_proof_changed')
            else:
                need(frozen.get('sha256') == row['sha256'] and 'link' not in frozen
                     and bool(frozen['mode'] & 0o111) == row['executable'], 'mirror_source_mode_proof_changed')
        bind_posix_inventory(ws/suffix, inventory, {**evidence_ref, 'inventory_key': key})
    return {'workspace': str(ws), 'guest_workspace': receipt['workspace'], 'receipt': dict(evidence_ref),
            'case_id': receipt['case_id'], 'round': receipt['round'], 'attempt_id': receipt['attempt_id'],
            'binding': receipt['binding']}
