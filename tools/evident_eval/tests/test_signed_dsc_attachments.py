import base64
import hashlib
from pathlib import Path
import tarfile
import tempfile
from types import SimpleNamespace
import unittest

from tools.evident_eval.signed_dsc_attachments import install_signed_dsc_reader


PACKAGE = {'package': {'name': 'demo', 'version': '1.0-1'}}
ORIG = 'demo_1.0.orig.tar.xz'
SIGNATURE = ORIG + '.asc'
ARMOR = (b'-----BEGIN PGP SIGNATURE-----\n\n' + base64.b64encode(b'\xc2\x03\x04\x00\x01')
         + b'\n-----END PGP SIGNATURE-----\n')


class SignedDscAttachments(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.inspected = []
        self.original_calls = []

        def original(source, case):
            self.original_calls.append((source, case))
            return 'original result'

        def inspect(path, *, strip_first_component):
            self.inspected.append((path.name, strip_first_component))
            with tarfile.open(path) as archive:
                self.assertIn('demo-1.0', archive.getnames())
            return []

        self.native = SimpleNamespace(_dsc=original, _fields=self.fields,
                                      _name=self.checked_name, _plain=lambda p: p,
                                      _sha=lambda p: hashlib.sha256(p.read_bytes()).hexdigest(),
                                      inspect_tar=inspect)
        install_signed_dsc_reader(self.native)

    @staticmethod
    def fields(text):
        prefix, rows = text.split('Checksums-Sha256:', 1)
        return dict(line.split(': ', 1) for line in prefix.splitlines() if line) | {'Checksums-Sha256': rows}

    @staticmethod
    def checked_name(name):
        if name.startswith('/') or '..' in name.split('/'):
            raise ValueError('invalid_name')

    def make(self, *, signature_name=SIGNATURE, signature=ARMOR, include_archive=True, corrupt_archive=False):
        attachments = []
        if include_archive:
            path = self.root / ORIG
            if corrupt_archive:
                path.write_bytes(b'not an archive')
            else:
                with tarfile.open(path, 'w:xz') as archive:
                    item = tarfile.TarInfo('demo-1.0')
                    item.type = tarfile.DIRTYPE
                    archive.addfile(item)
            attachments.append(path)
        if signature_name is not None:
            path = self.root / signature_name
            path.write_bytes(signature)
            attachments.append(path)
        rows = [(hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_size, p.name) for p in attachments]
        (self.root / 'demo_1.0-1.dsc').write_text('Source: demo\nVersion: 1.0-1\nChecksums-Sha256:\n'
            + ''.join(f' {sha} {size} {name}\n' for sha, size, name in rows), encoding='utf-8')

    def test_detached_signature_preserved_and_only_archive_inspected(self):
        self.make()
        dsc, refs = self.native._dsc(self.root, PACKAGE)
        self.assertEqual(dsc.name, 'demo_1.0-1.dsc')
        self.assertEqual(self.inspected, [(ORIG, True)])
        self.assertEqual([row['name'] for row in refs], [ORIG, SIGNATURE])
        self.assertEqual(refs[1]['sha256'], hashlib.sha256(ARMOR).hexdigest())
        self.assertEqual((self.root / SIGNATURE).read_bytes(), ARMOR)

    def test_normal_dsc_keeps_original_reader(self):
        self.make(signature_name=None)
        self.assertEqual(self.native._dsc(self.root, PACKAGE), 'original result')
        self.assertEqual(self.original_calls, [(self.root, PACKAGE)])

    def test_detached_signature_requires_bound_companion(self):
        self.make(include_archive=False)
        with self.assertRaisesRegex(ValueError, 'signature_companion'):
            self.native._dsc(self.root, PACKAGE)

    def test_invalid_signature_and_unknown_role_fail_closed(self):
        self.make(signature=b'not armor')
        with self.assertRaisesRegex(ValueError, 'signature_format'):
            self.native._dsc(self.root, PACKAGE)
        self.make(signature_name='demo_1.0.debian.tar.xz.asc')
        with self.assertRaisesRegex(ValueError, 'signature_role'):
            self.native._dsc(self.root, PACKAGE)

    def test_bad_archive_still_rejected(self):
        self.make(corrupt_archive=True)
        with self.assertRaisesRegex(ValueError, 'invalid_dsc_source_archive'):
            self.native._dsc(self.root, PACKAGE)

    def test_dsc_cannot_replace_signature_or_escape(self):
        self.make()
        (self.root / SIGNATURE).write_bytes(ARMOR.replace(b'\n\n', b'\nX\n'))
        with self.assertRaisesRegex(ValueError, 'checksum_mismatch'):
            self.native._dsc(self.root, PACKAGE)
        dsc = self.root / 'demo_1.0-1.dsc'
        dsc.write_text(dsc.read_text().replace(SIGNATURE, '../' + SIGNATURE), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'invalid_name|invalid_dsc_source_name'):
            self.native._dsc(self.root, PACKAGE)
