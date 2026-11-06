"""Normalize and verify candidate source modes before the pinned VM dispatch."""
from contextlib import contextmanager
import hashlib
import re
import stat


CANDIDATE_MODE = 0o644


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


def ssh_transport(bridge, vm):
    """Use the pinned bridge, wrapping only the connection used to execute."""
    class TrialTransport(bridge.SshTransport):
        def execute(self, request, files, destination):
            files = tuple(files)
            expected = _candidate_paths(self.vm['remote_root'], request, files)

            class UploadTransport(bridge.SshTransport):
                def _connect(self):
                    return _CandidateConnection(super()._connect(), expected)

            return UploadTransport(self.vm).execute(request, files, destination)

    return TrialTransport(vm)
