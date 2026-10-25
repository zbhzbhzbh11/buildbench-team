"""Independent hand-written tar boundaries; no Case builds or native Windows links."""
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import vm_posix_archive as archive_api


def hand_tar(path, members):
    """members are literal (name, kind, mode, bytes-or-link-target) tuples."""
    with tarfile.open(path, "w") as output:
        for name, kind, mode, payload in members:
            member = tarfile.TarInfo(name)
            member.mode = mode
            if kind == "directory":
                member.type = tarfile.DIRTYPE
                output.addfile(member)
            elif kind == "symlink":
                member.type = tarfile.SYMTYPE
                member.linkname = payload
                output.addfile(member)
            else:
                member.size = len(payload)
                output.addfile(member, io.BytesIO(payload))


def receipt_fixture(root, *, file_mode=0o750, file_bytes=b"payload\n",
                    duplicate_receipt=False, duplicate_declaration=False,
                    receipt_mode=0o600):
    # Expected payload and permissions are fixed literals, independent of index output.
    declaration = {"path": "workspace/payload.txt", "mode": 0o750,
                   "bytes": 8, "sha256": hashlib.sha256(b"payload\n").hexdigest()}
    declared = [declaration]
    if duplicate_declaration:
        declared.append(dict(declaration))
    raw = {"schema": "evident-vm-agent-receipt-v1", "files": declared}
    encoded = (json.dumps(raw, sort_keys=True) + "\n").encode("utf-8")
    receipt_member = ("receipt.json", "file", receipt_mode, encoded)
    members = [receipt_member, ("workspace/payload.txt", "file", file_mode, file_bytes)]
    if duplicate_receipt:
        members.append(receipt_member)
    destination = root / "receipt-evidence.tar"
    hand_tar(destination, members)
    return destination, raw, hashlib.sha256(encoded).hexdigest()


class ArchiveBoundaryTests(unittest.TestCase):
    def temporary(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Path(directory.name)

    def test_source_root_symlink_cannot_be_accepted_as_a_source_directory(self):
        root = self.temporary()
        # A relative target is still outside a source whose root is the link itself.
        # The tar has no child under that link, so parent checks alone cannot catch it.
        for label, link_name, target in (
                ("plain-root", "tree", "outside"),
                ("nested-root", "workspace/tree", "sibling")):
            with self.subTest(label=label):
                source = root / (label + ".tar")
                destination = root / (label + "-view")
                hand_tar(source, [(link_name, "symlink", 0o777, target)])
                with self.assertRaises(ValueError,
                        msg="an explicitly declared source root must be a directory"):
                    archive_api.store_archive_view(source, destination, roots=[link_name])
                self.assertFalse(destination.exists(), "reject the archive before derived writes")

    def test_directory_only_source_keeps_empty_directory_and_special_mode_bits(self):
        root = self.temporary()
        source = root / "directories.tar"
        hand_tar(source, [("tree", "directory", 0o2750, b""),
                          ("tree/sealed", "directory", 0o000, b"")])
        result = archive_api.validate_archive(source, roots=["tree"])
        self.assertEqual([(item["path"], item["kind"], item["mode"])
                          for item in result["entries"]],
                         [("tree", "directory", 0o2750),
                          ("tree/sealed", "directory", 0o000)])

    def test_directory_spelling_aliases_cannot_bypass_duplicate_detection(self):
        root = self.temporary()
        source = root / "duplicate-directory-alias.tar"
        hand_tar(source, [("tree/empty", "directory", 0o700, b""),
                          ("tree/empty/", "directory", 0o755, b"")])
        with self.assertRaises(ValueError):
            archive_api.validate_archive(source, roots=["tree"])

    def test_internal_path_aliases_are_rejected_before_any_view_is_created(self):
        root = self.temporary()
        for label, member_name in (("dot", "tree/./leaf"),
                                   ("double", "tree//leaf"),
                                   ("parent", "tree/branch/../leaf")):
            with self.subTest(label=label):
                source = root / (label + ".tar")
                destination = root / (label + "-view")
                hand_tar(source, [(member_name, "file", 0o644, b"x")])
                with self.assertRaises(ValueError):
                    archive_api.store_archive_view(source, destination, roots=["tree"])
                self.assertFalse(destination.exists())

    def test_chained_link_with_path_suffix_cannot_escape_source_root(self):
        root = self.temporary()
        source = root / "chain-with-suffix.tar"
        # Resolving entry must expand the intermediate step before processing final.
        hand_tar(source, [("tree/entry", "symlink", 0o777, "doors/step/final"),
                          ("tree/doors/step", "symlink", 0o777, "../../outside")])
        destination = root / "chain-view"
        with self.assertRaises(ValueError):
            archive_api.store_archive_view(source, destination, roots=["tree"])
        self.assertFalse(destination.exists())

    def test_regular_file_parent_is_refused_in_both_tar_orders(self):
        root = self.temporary()
        parent = ("tree/node", "file", 0o644, b"file")
        child = ("tree/node/child", "file", 0o644, b"child")
        for label, members in (("parent-first", [parent, child]),
                               ("child-first", [child, parent])):
            with self.subTest(label=label):
                source = root / (label + ".tar")
                destination = root / (label + "-view")
                hand_tar(source, members)
                with self.assertRaises(ValueError):
                    archive_api.store_archive_view(source, destination, roots=["tree"])
                self.assertFalse(destination.exists())

    def test_duplicate_raw_receipt_member_is_refused(self):
        root = self.temporary()
        source, raw, digest = receipt_fixture(root, duplicate_receipt=True)
        with self.assertRaises(ValueError):
            archive_api.validate_receipt_archive(source, raw, receipt_sha256=digest,
                                                 receipt_mode=0o600)

    def test_duplicate_file_declaration_in_receipt_is_refused(self):
        root = self.temporary()
        source, raw, digest = receipt_fixture(root, duplicate_declaration=True)
        with self.assertRaises(ValueError):
            archive_api.validate_receipt_archive(source, raw, receipt_sha256=digest,
                                                 receipt_mode=0o600)

    def test_tar_file_mode_size_and_digest_must_match_unchanged_receipt(self):
        # The embedded receipt bytes remain valid in every subcase. These failures
        # must be detected against the actual member, not a mismatched raw JSON hash.
        for label, kwargs in (("mode", {"file_mode": 0o640}),
                              ("size", {"file_bytes": b"payload\nextra"}),
                              ("digest", {"file_bytes": b"changed\n"}),
                              ("receipt-mode", {"receipt_mode": 0o644})):
            with self.subTest(label=label):
                root = self.temporary()
                source, raw, digest = receipt_fixture(root, **kwargs)
                with self.assertRaises(ValueError):
                    archive_api.validate_receipt_archive(source, raw, receipt_sha256=digest,
                                                         receipt_mode=0o600)

    def test_archive_index_and_view_never_call_any_host_symlink_constructor(self):
        root = self.temporary()
        source = root / "link-only.tar"
        hand_tar(source, [("tree", "directory", 0o750, b""),
                          ("tree/pending", "symlink", 0o777, "generated/later")])
        with patch.object(Path, "symlink_to", side_effect=AssertionError("host Path.symlink_to")) as path_link, \
             patch.object(os, "symlink", side_effect=AssertionError("host os.symlink")) as os_link:
            archive_api.store_archive_view(source, root / "view", roots=["tree"])
            path_link.assert_not_called()
            os_link.assert_not_called()
        self.assertFalse((root / "view/tree").exists())

    @unittest.skipUnless(os.name == "nt", "Windows native-materialization guard")
    def test_windows_capture_and_restore_refuse_before_materialization(self):
        root = self.temporary()
        source = root / "tree.tar"
        hand_tar(source, [("tree", "directory", 0o750, b""),
                          ("tree/link", "symlink", 0o777, "missing")])
        with patch.object(Path, "symlink_to", side_effect=AssertionError("Windows Path.symlink_to")) as path_link, \
             patch.object(os, "symlink", side_effect=AssertionError("Windows os.symlink")) as os_link:
            with self.assertRaises(ValueError):
                archive_api.restore_archive(source, root / "restore", roots=["tree"])
            with self.assertRaises(ValueError):
                archive_api.capture_trees({"tree": root}, root / "capture.tar")
            path_link.assert_not_called()
            os_link.assert_not_called()
        self.assertFalse((root / "restore").exists())
        self.assertFalse((root / "capture.tar").exists())


if __name__ == "__main__":
    unittest.main()