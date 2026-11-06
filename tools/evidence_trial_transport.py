"""Candidate uploads and narrowly scoped readback for the pinned VM bridge."""
from contextlib import ExitStack, contextmanager
import errno
import hashlib
import io
import json
import re
import stat
import sys


CANDIDATE_MODE = 0o644
_RECEIPT_OBJECTS = {
    'output/build-result.json': 'validator_result',
    'output/build-diagnostics.json': 'validator_diagnostics',
}


@contextmanager
def candidate_upload(sftp, path, expected):
    """Use the bridge's exclusive write and verify the complete remote file."""
    with sftp.open(path, 'wx') as stream:
        yield stream
    info = sftp.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_size != expected['bytes']:
        raise ValueError('candidate_upload_type_or_size_changed')
    sftp.chmod(path, CANDIDATE_MODE)
    info = sftp.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_size != expected['bytes'] or stat.S_IMODE(info.st_mode) != CANDIDATE_MODE:
        raise ValueError('candidate_upload_metadata_changed')
    digest = hashlib.sha256()
    with sftp.open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    if digest.hexdigest() != expected['sha256']:
        raise ValueError('candidate_upload_hash_changed')


def _candidate_paths(remote_root, request, files):
    attempt = request['attempt_id']
    if not re.fullmatch('[0-9a-f]{32}', attempt):
        raise ValueError('candidate_upload_attempt_invalid')
    rows = request['source_files']
    if rows != [row for row, _ in files]:
        raise ValueError('candidate_upload_manifest_changed')
    expected = {}
    dsc_hashes = []
    for row in rows:
        name = row['name']
        if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*', name)
                or type(row['bytes']) is not int or row['bytes'] < 1
                or not re.fullmatch('[0-9a-f]{64}', row['sha256'])):
            raise ValueError('candidate_upload_reference_invalid')
        path = f'{remote_root}/{attempt}/input/{name}'
        if path in expected:
            raise ValueError('candidate_upload_reference_duplicated')
        expected[path] = row
        if name.endswith('.dsc'):
            dsc_hashes.append(row['sha256'])
    if dsc_hashes != [request['dsc_sha256']]:
        raise ValueError('candidate_upload_DSC_binding_changed')
    return expected


class _CandidateSftp:
    def __init__(self, sftp, expected, verified):
        self.sftp = sftp
        self.expected = expected
        self.verified = verified

    def __getattr__(self, name):
        return getattr(self.sftp, name)

    def open(self, path, mode):
        if mode == 'wx' and path in self.expected:
            return self._upload(path)
        return self.sftp.open(path, mode)

    @contextmanager
    def _upload(self, path):
        with candidate_upload(self.sftp, path, self.expected[path]) as stream:
            yield stream
        self.verified.add(path)


class _CandidateConnection:
    def __init__(self, connection, expected):
        self.connection = connection
        self.expected = expected
        self.verified = set()

    @contextmanager
    def open_sftp(self):
        with self.connection.open_sftp() as sftp:
            yield _CandidateSftp(sftp, self.expected, self.verified)

    def exec_command(self, command, **kwargs):
        if self.verified != self.expected.keys():
            raise ValueError('candidate_upload_readback_incomplete')
        return self.connection.exec_command(command, **kwargs)

    def close(self):
        self.connection.close()


class _ReceiptSftp:
    """Supply exact bytes already authenticated in a terminal VM receipt."""

    def __init__(self, sftp, remote, remote_root, raw, request, bridge):
        self.sftp = sftp
        self.remote = remote
        self.remote_root = remote_root
        self.raw = raw
        self.request = request
        self.bridge = bridge
        self.paths = {remote + '/' + name: name for name in _RECEIPT_OBJECTS}

    def __getattr__(self, name):
        return getattr(self.sftp, name)

    def open(self, path, mode):
        if mode == 'rb' and path in self.paths:
            return self._open_receipt_file(path)
        return self.sftp.open(path, mode)

    @contextmanager
    def _open_receipt_file(self, path):
        with ExitStack() as stack:
            try:
                stream = stack.enter_context(self.sftp.open(path, 'rb'))
            except OSError as error:
                if error.errno != errno.EACCES:
                    raise
                stream = stack.enter_context(io.BytesIO(self._receipt_bytes(path)))
            yield stream

    def _receipt_bytes(self, path):
        request, raw = self.request, self.raw
        if not isinstance(request, dict) or not isinstance(raw, dict):
            raise ValueError('receipt_readback_request_changed')
        attempt = request.get('attempt_id')
        if (not isinstance(attempt, str) or not re.fullmatch('[0-9a-f]{32}', attempt)
                or self.remote != f'{self.remote_root}/{attempt}'):
            raise ValueError('receipt_readback_request_changed')
        bound = {key: request.get(key) for key in ('attempt_id', 'case_id', 'round', 'candidate_hash',
                                                  'dsc_sha256', 'source_files')}
        route = request.get('route', {})
        bound.update(vm_uuid=request.get('expected_vm_uuid'), engine_id=request.get('expected_engine_id'),
                     image_id=route.get('image_id'), script_sha256=route.get('script_sha256'))
        if 'catalog_binding' in request:
            bound['catalog_helper_sha256'] = request.get('catalog_helper_sha256')
        if (raw.get('schema') != 'evident-vm-receipt-v1'
                or raw.get('feedback_source') != 'local_development'
                or raw.get('request_sha256') != self.bridge.request_digest(request)
                or any(value is None or raw.get(key) != value for key, value in bound.items())
                or any(raw.get(key) is not True for key in ('immutable_case_verified', 'input_verified', 'log_complete'))):
            raise ValueError('receipt_readback_request_changed')

        name = self.paths[path]
        value = raw.get(_RECEIPT_OBJECTS[name])
        if not isinstance(value, dict) or value.get('case_id') != request['case_id']:
            raise ValueError('receipt_readback_object_invalid')
        entries = [item for item in raw['files'] if item['path'] == name]
        if len(entries) != 1:
            raise ValueError('receipt_readback_inventory_invalid')
        entry = entries[0]
        data = (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n').encode('utf-8')
        if len(data) != entry['bytes'] or hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise ValueError('receipt_readback_bytes_changed')
        info = self.sftp.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size != entry['bytes']:
            raise ValueError('receipt_readback_remote_file_changed')
        print(f"VM receipt readback {name} sha256={entry['sha256']}", file=sys.stderr)
        return data


def ssh_transport(bridge, vm):
    """Retain the pinned collector and its exclusive local evidence writes."""
    class TrialTransport(bridge.SshTransport):
        def _collect(self, sftp, remote, raw, destination, *, request=None):
            readback = _ReceiptSftp(sftp, remote, self.vm['remote_root'], raw, request, bridge)
            return super()._collect(readback, remote, raw, destination, request=request)

        def execute(self, request, files, destination):
            files = tuple(files)
            expected = _candidate_paths(self.vm['remote_root'], request, files)

            class UploadTransport(TrialTransport):
                def _connect(self):
                    return _CandidateConnection(super()._connect(), expected)

            return bridge.SshTransport.execute(UploadTransport(self.vm), request, files, destination)

    return TrialTransport(vm)
