"""Prepare the exact initial log delivered to a Linux Hosted Agent."""

import hashlib
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory

from . import case_catalog as catalog
from .source import save
from .website_r1_inputs import prepare_log


MAX_ORIGINAL_LOG_BYTES = 3 * 1024**3
MAX_EXCERPT_BYTES = 256 * 1024
CHUNK_BYTES = 1024 * 1024


def _file_identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _copy_log(source, destination, expected_bytes):
    digest = hashlib.sha256()
    copied = 0
    with source.open('rb') as incoming, destination.open('xb') as output:
        for chunk in iter(lambda: incoming.read(CHUNK_BYTES), b''):
            copied += len(chunk)
            catalog.need(copied <= expected_bytes, 'frozen_original_log_size_changed')
            digest.update(chunk)
            output.write(chunk)
    catalog.need(copied == expected_bytes, 'frozen_original_log_size_changed')
    return digest.hexdigest()


def prepare_initial_log(source_ref, input_directory, *, max_agent_bytes, allow_excerpt=False):
    """Verify frozen input bytes and publish a full log or an explicitly scoped excerpt.

    The caller binds max_agent_bytes and excerpt support to the selected ZIP.
    The raw input stays on the operator's filesystem and is never copied when
    excerpting. The result records precisely what the Agent can read.
    """
    catalog.need(type(max_agent_bytes) is int and 0 < max_agent_bytes <= MAX_ORIGINAL_LOG_BYTES,
                 'selected_Agent_log_limit_required')
    catalog.need(isinstance(source_ref, dict)
                 and type(source_ref.get('bytes')) is int and source_ref['bytes'] > 0
                 and isinstance(source_ref.get('sha256'), str)
                 and re.fullmatch('[0-9a-f]{64}', source_ref['sha256']),
                 'frozen_original_log_reference_required')
    source = catalog.plain(source_ref.get('path'))
    before = source.stat()
    catalog.need(stat.S_ISREG(before.st_mode), 'original_log_must_be_regular')
    catalog.need(before.st_size == source_ref['bytes'], 'frozen_original_log_size_changed')
    catalog.need(before.st_size <= MAX_ORIGINAL_LOG_BYTES, 'original_log_exceeds_Runner_input_limit')
    excerpted = before.st_size > max_agent_bytes
    catalog.need(not excerpted or allow_excerpt is True, 'original_log_exceeds_selected_Agent_limit')

    directory = catalog.plain(Path(input_directory).absolute())
    target = catalog.plain(directory / 'initial-build.log')
    record_path = catalog.plain(directory / 'log-input.json')
    catalog.need(not target.exists() and not record_path.exists(), 'preserve_existing_log_input')
    directory.mkdir(parents=True, exist_ok=True)
    original = {'path': str(source_ref['path']), 'bytes': source_ref['bytes'], 'sha256': source_ref['sha256']}

    with TemporaryDirectory(prefix='log-stage-', dir=directory) as stage:
        staged = Path(stage) / 'initial-build.log'
        if excerpted:
            record = prepare_log(
                source,
                staged,
                threshold=max_agent_bytes,
                limit=min(MAX_EXCERPT_BYTES, max_agent_bytes),
                full_entry='verified original retained by the Runner. Agent log tools read this excerpt only.',
                expected_original_bytes=before.st_size,
            )
            computed_sha256 = record['original']['sha256']
        else:
            computed_sha256 = _copy_log(source, staged, before.st_size)
            record = {
                'Agent_input': {'bytes': before.st_size, 'sha256': computed_sha256},
                'excerpted': False,
                'rule': 'original_bytes',
                'threshold': max_agent_bytes,
            }
        catalog.need(_file_identity(source.stat()) == _file_identity(before)
                     and computed_sha256 == original['sha256'], 'frozen_original_log_identity_changed')
        record.update(
            schema='buildbench-hosted-round-log-v1',
            original=original,
            Agent_access={
                'scope': 'excerpt_only' if excerpted else 'full_input',
                'line_numbering': 'physical_excerpt_lines' if excerpted else 'physical_original_lines',
                'original_line_prefixes': excerpted,
            },
        )
        record['Agent_input']['path'] = str(target)
        staged.rename(target)
        save(record_path, record)
    return record
