"""Candidate upload permission checks around the pinned SSH execution path."""
from contextlib import contextmanager
import hashlib
import io
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest

from tools import evidence_trial_transport as transport
from tools import evidence_trial_validate as validator


class ScriptedSftp:
    def __init__(self, fault=None):
        self.files = {}
        self.chmod_calls = []
        self.fault = fault

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def mkdir(self, path):
        pass

    @contextmanager
    def open(self, path, mode):
        if mode == 'wx':
            assert path not in self.files
            with io.BytesIO() as file:
                yield file
                self.files[path] = (file.getvalue(), stat.S_IFREG | 0o664)
        else:
            data, _ = self.files[path]
            if self.fault == 'hash' and '/input/' in path:
                data = b'x' * len(data)
            yield io.BytesIO(data)

    def lstat(self, path):
        data, mode = self.files[path]
        if self.fault == 'symlink':
            mode = stat.S_IFLNK | 0o777
        if self.fault == 'size':
            data = data + b'x'
        return SimpleNamespace(st_mode=mode, st_size=len(data))

    def chmod(self, path, mode):
        self.chmod_calls.append((path, mode))
        if self.fault == 'chmod':
            raise PermissionError('scripted chmod refusal')
        if self.fault != 'mode':
            self.files[path] = (self.files[path][0], stat.S_IFREG | mode)


class ScriptedConnection:
    def __init__(self, sftp):
        self.sftp = sftp
        self.commands = []
        self.closed = False

    def open_sftp(self):
        return self.sftp

    def exec_command(self, command, timeout):
        self.commands.append(command)
        remote = next(iter(self.sftp.files)).removesuffix('/request.json')
        self.sftp.files[remote+'/receipt.json'] = (b'{}', stat.S_IFREG | 0o664)
        return None, SimpleNamespace(channel=SimpleNamespace(recv_exit_status=lambda:0)), None

    def close(self):
        self.closed = True


class CandidateUploadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=validator.local_path('D:/竞赛/build-bench/tmp'))
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.bridge, _ = validator.load_runner()
        self.files = []
        for name, data in (('eegdev.dsc', b'dsc fixture'), ('eegdev.tar.xz', b'archive fixture')):
            path = self.directory/name
            path.write_bytes(data)
            self.files.append(({'name':name,'sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data)},path))
        self.remote = '/opt/buildbench-results/scratch/'+'a'*32
        self.request = {'attempt_id':'a'*32,'route':{'kind':'rcran','inner_timeout_seconds':30},
                        'source_files':[row for row,_ in self.files], 'dsc_sha256':self.files[0][0]['sha256']}

    def scripted_transport(self, fault=None):
        sftp = ScriptedSftp(fault)
        connection = ScriptedConnection(sftp)

        class PinnedBridgeWithScriptedConnection(self.bridge.SshTransport):
            def _connect(self):
                return connection

            def _collect(self, *args, **kwargs):
                pass

        bridge = SimpleNamespace(SshTransport=PinnedBridgeWithScriptedConnection)
        ssh = transport.ssh_transport(bridge, {'remote_root':'/opt/buildbench-results/scratch'})
        return ssh, connection, sftp

    def test_pinned_bridge_upload_normalizes_only_candidate_files_before_launch(self):
        ssh, connection, sftp = self.scripted_transport()
        self.assertEqual(ssh.execute(self.request,self.files,self.directory), {})
        self.assertEqual(sftp.chmod_calls, [(self.remote+'/input/'+row['name'],0o644) for row,_ in self.files])
        self.assertEqual(sftp.files[self.remote+'/worker.py'][1], stat.S_IFREG | 0o664)
        self.assertEqual(sftp.files[self.remote+'/request.json'][1], stat.S_IFREG | 0o664)
        self.assertEqual(len(connection.commands),1)
        self.assertTrue(connection.closed)

    def test_chmod_or_readback_failure_never_launches_the_worker(self):
        for fault in ('chmod','mode','hash','size','symlink'):
            with self.subTest(fault=fault):
                ssh, connection, _ = self.scripted_transport(fault)
                with self.assertRaises((OSError, ValueError)):
                    ssh.execute(self.request,self.files,self.directory)
                self.assertEqual(connection.commands,[])
                self.assertTrue(connection.closed)

    def test_unbound_candidate_file_never_launches_the_worker(self):
        ssh, connection, sftp = self.scripted_transport()
        with self.assertRaisesRegex(ValueError,'candidate_upload_manifest_changed'):
            ssh.execute(self.request,self.files[:1],self.directory)
        self.assertEqual(connection.commands,[])
        self.assertEqual(sftp.files,{})
