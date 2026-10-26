from pathlib import Path
import tempfile
import unittest

from tools.evident_eval import vm_worker as w


class EmulatorTests(unittest.TestCase):
    def test_native_target_still_binds_emulator_used_by_arm64_tool_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);binary=root/'qemu';binary.write_bytes(b'pinned tool emulator')
            handler=root/'handler';handler.write_text('enabled\ninterpreter '+str(binary)+'\nflags: F\n')
            tool=dict(binary=str(binary),qemu_sha256=w.sha(binary),handler_path=str(handler),
                handler_sha256=w.sha(handler),interpreter_path=str(binary))
            cpu=dict(mode='native',model=None,tool_emulator=tool)
            w.verify_catalog_emulator(cpu,{})
            binary.write_bytes(b'changed')
            with self.assertRaisesRegex(w.Refused,'QEMU identity'):w.verify_catalog_emulator(cpu,{})

    def test_handler_retarget_and_binary_alias_mismatch_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);binary=root/'qemu';binary.write_bytes(b'pinned')
            other=root/'other';other.write_bytes(b'pinned')
            handler=root/'handler';handler.write_text('interpreter '+str(other)+'\n')
            cpu=dict(mode='qemu',qemu_sha256=w.sha(binary),handler_path=str(handler),
                handler_sha256=w.sha(handler),interpreter_path=str(binary))
            with self.assertRaisesRegex(w.Refused,'interpreter identity'):
                w.verify_catalog_emulator(cpu,dict(qemu_binary=str(binary)))


if __name__=='__main__':unittest.main()
