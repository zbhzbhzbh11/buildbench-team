import importlib
import tempfile
import unittest
from pathlib import Path


class ElfPayloadTests(unittest.TestCase):
    def module(self):
        try:
            return importlib.import_module('tools.evident_eval.elf')
        except ImportError:
            self.fail('ELF payload architecture verification is missing')

    def elf(self, machine, elfclass=2, data=1):
        value = bytearray(64)
        value[:7] = b'\x7fELF' + bytes((elfclass, data, 1))
        value[16:18] = (2).to_bytes(2, 'little')
        value[18:20] = machine.to_bytes(2, 'little' if data == 1 else 'big')
        return bytes(value)

    def test_machine_class_endianness_and_truncation_are_enforced(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'binary'
            for target, machine in [('amd64', 62), ('arm64', 183), ('riscv64', 243)]:
                p.write_bytes(self.elf(machine))
                self.assertEqual(module.inspect_elf(p, target)['machine'], machine)
            for raw in (self.elf(62), self.elf(243, 1), self.elf(243, 2, 2), b'\x7fELF'):
                p.write_bytes(raw)
                with self.assertRaises(ValueError):
                    module.inspect_elf(p, 'riscv64')

    def test_non_elf_is_allowed_and_all_package_cannot_hide_machine_code(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'data'
            p.write_text('ordinary data')
            self.assertIsNone(module.inspect_elf(p, 'riscv64'))
            p.write_bytes(self.elf(243))
            with self.assertRaisesRegex(ValueError, 'independent'):
                module.inspect_elf(p, 'riscv64', package_arch='all')

