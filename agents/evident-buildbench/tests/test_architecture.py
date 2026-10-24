import json
import tempfile
import unittest
from pathlib import Path
from src.case_adapter import CaseContext


class ArchitectureTests(unittest.TestCase):
    def load(self, root, source, target, **platform):
        for folder in ('input', 'work/repo', 'output'):
            (root / folder).mkdir(parents=True, exist_ok=True)
        (root / 'input/initial-build.log').write_text('error: architecture mismatch\n')
        (root / 'input/case.json').write_text(json.dumps({
            'case_id': 'architecture-test', 'platform': {
                'source_arch': source, 'target_arch': target, **platform}}))
        return CaseContext.load(root)

    def test_all_six_directions_are_accepted(self):
        for source in ('x86_64', 'aarch64', 'riscv64'):
            for target in ('x86_64', 'aarch64', 'riscv64'):
                if source == target:
                    continue
                with self.subTest(source=source, target=target), tempfile.TemporaryDirectory() as d:
                    try:
                        ctx = self.load(Path(d), source, target,
                                        direction=source + '-to-' + target)
                    except ValueError as exc:
                        self.fail('required direction rejected: ' + str(exc))
                    self.assertEqual((ctx.source_arch, ctx.target_arch), (source, target))

    def test_aliases_are_normalized(self):
        with tempfile.TemporaryDirectory() as d:
            try:
                ctx = self.load(Path(d), 'arm64', 'risc-v64')
            except ValueError as exc:
                self.fail('required alias rejected: ' + str(exc))
            self.assertEqual((ctx.source_arch, ctx.target_arch), ('aarch64', 'riscv64'))

    def test_conflicting_direction_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError, 'direction'):
                self.load(Path(d), 'arm64', 'amd64', direction='riscv64-to-x86_64')

    def test_unknown_and_32bit_targets_are_rejected(self):
        for value in (None, '', 'x86', 'i386', 'riscv32', 'unknown'):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as d:
                with self.assertRaises(ValueError):
                    self.load(Path(d), 'amd64', value)

    def test_case_metadata_is_utf8_independent_of_host_locale(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.load(root,'riscv64','arm64')
            p=root/'input/case.json'
            data=json.loads(p.read_text());data['description']='架构迁移验证'
            p.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
            self.assertEqual(CaseContext.load(root).raw['description'],'架构迁移验证')


    def test_real_dataset_case_ids_accept_underscore_but_reject_paths(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.load(root,'x86_64','riscv64')
            path=root/'input/case.json';data=json.loads(path.read_text())
            for cid in ('local-noble-x86_64-riscv64-wlrctl-5183d65fdbbc','../escape','a/b','a\\b','a b'):
                data['case_id']=cid;path.write_text(json.dumps(data),encoding='utf-8')
                if cid.startswith('local-'):
                    self.assertEqual(CaseContext.load(root).case_id,cid)
                else:
                    with self.assertRaises(ValueError):CaseContext.load(root)