"""Candidate upload and terminal readback checks around the pinned bridge."""
from contextlib import contextmanager
import errno
import hashlib
import io
import json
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
        self.read_errors = {}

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
            if path in self.read_errors:
                raise OSError(self.read_errors[path], 'scripted SFTP read refusal')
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
    def __init__(self, sftp, receipt=b'{}'):
        self.sftp = sftp
        self.receipt = receipt
        self.commands = []
        self.closed = False

    def open_sftp(self):
        return self.sftp

    def exec_command(self, command, timeout):
        self.commands.append(command)
        remote = next(path for path in self.sftp.files if path.endswith('/request.json')).removesuffix('/request.json')
        self.sftp.files[remote+'/receipt.json'] = (self.receipt, stat.S_IFREG | 0o664)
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


class ReceiptReadbackTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=validator.local_path('D:/竞赛/build-bench/tmp'))
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.bridge, _ = validator.load_runner()
        self.remote_root = '/opt/buildbench-results/scratch'
        self.remote = self.remote_root + '/' + 'b' * 32
        source = self.directory / 'digest.dsc'
        source.write_bytes(b'dsc fixture')
        source_row = {'name': source.name, 'bytes': source.stat().st_size,
                      'sha256': hashlib.sha256(source.read_bytes()).hexdigest()}
        self.files = [(source_row, source)]
        self.request = {
            'attempt_id': 'b' * 32, 'case_id': self.bridge.DIGEST, 'round': 1,
            'candidate_hash': 'c' * 64, 'dsc_sha256': source_row['sha256'], 'source_files': [source_row],
            'expected_vm_uuid': self.bridge.VM_UUID, 'expected_engine_id': self.bridge.ENGINE,
            'route': {'kind': 'digest', 'image_id': self.bridge.DIGEST_IMAGE,
                      'script_sha256': self.bridge.DIGEST_SCRIPT_SHA, 'inner_timeout_seconds': 30},
        }
        self.raw = {
            **{key: self.request[key] for key in ('attempt_id', 'case_id', 'round', 'candidate_hash', 'dsc_sha256', 'source_files')},
            'schema': 'evident-vm-receipt-v1', 'feedback_source': 'local_development',
            'request_sha256': self.bridge.request_digest(self.request),
            'vm_uuid': self.bridge.VM_UUID, 'engine_id': self.bridge.ENGINE,
            'image_id': self.bridge.DIGEST_IMAGE, 'script_sha256': self.bridge.DIGEST_SCRIPT_SHA,
            'immutable_case_verified': True, 'input_verified': True, 'log_complete': True,
            'status': 'passed', 'returncode': 0, 'check_returncode': 0, 'log': 'build.log', 'check_log': 'check.log',
            'final_probe': {'complete': True, 'processes': [], 'containers': []},
            'validator_result': {'case_id': self.bridge.DIGEST, 'detail': '测试', 'status': 'succeeded'},
            'validator_diagnostics': {'case_id': self.bridge.DIGEST, 'execution': {'stage': 'package_build'}},
        }
        self.payloads = {
            name: (json.dumps(self.raw[field], sort_keys=True, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
            for name, field in (('output/build-result.json', 'validator_result'),
                                ('output/build-diagnostics.json', 'validator_diagnostics'))
        }
        self.sftp = ScriptedSftp()
        entries = {**self.payloads, 'build.log': b'build done\n', 'check.log': b'check done\n', 'output/digest.deb': b'package'}
        self.raw['files'] = []
        for name, body in entries.items():
            path = self.remote + '/' + name
            self.sftp.files[path] = (body, stat.S_IFREG | (0o600 if name in self.payloads else 0o644))
            self.raw['files'].append({'path': name, 'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()})
        self.raw['artifacts'] = [self.raw['files'][-1]]

    def transport_for(self, read_errors=None):
        self.sftp.read_errors = read_errors if read_errors is not None else {
            self.remote + '/' + name: errno.EACCES for name in self.payloads
        }
        raw_bytes = self.bridge.request_bytes(self.raw)
        self.sftp.files[self.remote + '/receipt.json'] = (raw_bytes, stat.S_IFREG | 0o644)
        connection = ScriptedConnection(self.sftp, raw_bytes)

        class PinnedBridgeWithScriptedConnection(self.bridge.SshTransport):
            def _connect(self):
                return connection

        bridge = SimpleNamespace(SshTransport=PinnedBridgeWithScriptedConnection,
                                 request_digest=self.bridge.request_digest)
        return transport.ssh_transport(bridge, {'remote_root': self.remote_root}), connection

    def destination(self):
        return Path(tempfile.mkdtemp(dir=self.directory))

    def assert_verified(self, result, destination):
        self.assertEqual(self.bridge.verify_receipt(self.request, result, destination), self.raw)
        for name, expected in self.payloads.items():
            self.assertEqual((destination / name).read_bytes(), expected)

    def test_recover_uses_verified_exact_json_for_the_two_denied_receipt_files(self):
        ssh, connection = self.transport_for()
        destination = self.destination()
        self.assert_verified(ssh.recover(self.request, destination), destination)
        self.assertEqual(connection.commands, [])
        self.assertEqual(self.sftp.chmod_calls, [])

    def test_execute_preserves_upload_and_uses_the_same_pinned_collection(self):
        ssh, connection = self.transport_for()
        destination = self.destination()
        self.assert_verified(ssh.execute(self.request, self.files, destination), destination)
        self.assertEqual(len(connection.commands), 1)
        self.assertEqual(self.sftp.chmod_calls, [(self.remote + '/input/digest.dsc', 0o644)])

    def test_changed_receipt_object_does_not_replace_the_manifest_bound_bytes(self):
        self.raw['validator_result']['detail'] = '错字'
        ssh, _ = self.transport_for()
        with self.assertRaisesRegex(ValueError, 'receipt_readback_bytes_changed'):
            ssh.recover(self.request, self.destination())

    def test_changed_request_fields_cannot_authorize_readback(self):
        self.raw['dsc_sha256'] = 'd' * 64
        ssh, _ = self.transport_for()
        with self.assertRaisesRegex(ValueError, 'receipt_readback_request_changed'):
            ssh.recover(self.request, self.destination())

    def test_other_paths_and_errors_never_use_the_receipt_objects(self):
        for name, code in (('build.log', errno.EACCES), ('output/build-result.json', errno.EPERM),
                           ('output/build-result.json', errno.ENOENT)):
            with self.subTest(name=name, code=code):
                ssh, _ = self.transport_for({self.remote + '/' + name: code})
                with self.assertRaises(OSError) as caught:
                    ssh.recover(self.request, self.destination())
                self.assertEqual(caught.exception.errno, code)

    def test_existing_local_evidence_is_never_replaced_by_receipt_readback(self):
        ssh, _ = self.transport_for()
        destination = self.destination()
        changed = destination / 'output/build-result.json'
        changed.parent.mkdir()
        changed.write_bytes(b'preserved existing evidence')
        with self.assertRaisesRegex(ValueError, 'VM_recovery_existing_evidence_changed'):
            ssh.recover(self.request, destination)
        self.assertEqual(changed.read_bytes(), b'preserved existing evidence')
