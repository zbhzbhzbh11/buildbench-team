"""Real tiny Debian source packing only: no compiler, Agent or model."""
from copy import deepcopy
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
from types import ModuleType
import unittest


PROJECT=Path(__file__).resolve().parents[4]
NATIVE=PROJECT/'测试结果/generic059-pre-evidence-controller-baseline-20261103/operator_runtime/generic_hosted/native.py'
NATIVE_SHA='d94b208f74709e286d86d6fd0a6613fa1e0d760a51c200bbeb06bcaefd452bba'
ATTRIBUTES=b'changelog merge=dpkg-mergechangelogs\n'
ATTRIBUTES_SHA='df1a784e2cfe43da7202ce3dc69140945c71eab8fedc48546657a69b7732ce8e'
PATTERN='__buildbench_no_tar_exclusions__'


@unittest.skipUnless(os.name=='posix' and shutil.which('dpkg-source') and NATIVE.is_file(),
                     'existing Linux dpkg-source and frozen native helper required')
class SourcepackTests(unittest.TestCase):
    def setUp(self):
        raw=NATIVE.read_bytes();self.assertEqual(hashlib.sha256(raw).hexdigest(),NATIVE_SHA)
        self.native=ModuleType('sourcepack_fixture_frozen_native');self.native.__file__=str(NATIVE)
        exec(compile(raw,str(NATIVE),'exec',dont_inherit=True),self.native.__dict__)
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.workspace=self.root/'workspace';self.source=self.workspace/'work/repo/input'
        (self.workspace/'input/source').mkdir(parents=True);(self.workspace/'output').mkdir()
        self.source.mkdir(parents=True)
        upstream=self.root/'tiny-sourcepack-1.0';upstream.mkdir();(upstream/'hello.txt').write_text('original\n')
        orig=self.workspace/'input/source/tiny-sourcepack_1.0.orig.tar.gz'
        with tarfile.open(orig,'w:gz') as archive:archive.add(upstream,arcname=upstream.name)
        shutil.copy2(upstream/'hello.txt',self.source/'hello.txt')
        (self.source/'debian/source').mkdir(parents=True)
        (self.source/'debian/source/format').write_text('3.0 (quilt)\n')
        (self.source/'debian/control').write_text('Source: tiny-sourcepack\nSection: misc\nPriority: optional\n'
            'Maintainer: Fixture <fixture@example.invalid>\nStandards-Version: 4.6.2\n\n'
            'Package: tiny-sourcepack\nArchitecture: all\nDescription: tiny source-only fixture\n fixture\n')
        (self.source/'debian/changelog').write_text('tiny-sourcepack (1.0-1) unstable; urgency=medium\n\n'
            '  * Temporary fixture.\n\n -- Fixture <fixture@example.invalid>  Sat, 07 Nov 2026 00:00:00 +0000\n')
        self.rules=self.source/'debian/rules';self.rules.write_text('#!/usr/bin/make -f\n%:\n\tdh $@\n');self.rules.chmod(0o755)
        self.attributes=self.source/'debian/.gitattributes';self.attributes.write_bytes(ATTRIBUTES);self.attributes.chmod(0o644)
        self.assertEqual(len(ATTRIBUTES),37);self.assertEqual(hashlib.sha256(ATTRIBUTES).hexdigest(),ATTRIBUTES_SHA)
        self.case=dict(case_id='tiny-sourcepack-case',package=dict(name='tiny-sourcepack',version='1.0-1'))
        # Start from an actual DSC extraction, just as frozen prepare_input does.
        # This includes dpkg/quilt's original .pc metadata, so the positive test
        # can require complete tree equality rather than ignoring bookkeeping.
        seed=self.root/'seed-package';seed.mkdir();shutil.copytree(self.source,seed/'repo')
        shutil.copy2(orig,seed/orig.name)
        self.native._command(['dpkg-source','--auto-commit','--tar-ignore='+PATTERN,'-b','repo'],seed,seed/'build.log')
        dsc,_=self.native._dsc(seed,self.case)
        self.source.rename(self.root/'manual-seed')
        self.native._command(['dpkg-source','-x','--',str(dsc),str(self.source)],seed,seed/'extract.log')
        # Match the Runner's verified cleanup of dpkg's sibling attachment copy.
        staged=self.workspace/'work/repo'/orig.name
        if staged.exists():
            self.assertEqual(self.native._sha(staged),self.native._sha(orig));staged.unlink()
        self.native._save(self.workspace/'input/case.json',self.case)
        self.native._save(self.workspace/'work/repo/manifest.json',dict(case_id=self.case['case_id'],patch_policy={'allowed_paths':['input/**']}))
        self.baseline=self.native.tree_state(self.source)
        self.native._save(self.workspace/'output/native-baseline.json',dict(schema='generic-hosted-native-baseline-v1',
            source=self.baseline,preparation=dict(case_id=self.case['case_id'],
                manifest_sha256=self.native._sha(self.workspace/'work/repo/manifest.json')),
            immutable_inputs={str(p.relative_to(self.workspace)):self.native._sha(p)
                for p in (self.workspace/'input').rglob('*') if p.is_file()}))
        self.rules.write_text('#!/usr/bin/make -f\n# Agent-equivalent source edit only\n%:\n\tdh $@\n');self.rules.chmod(0o755)

    def export(self,name='new-export'):
        module=importlib.import_module('tools.old_route_sourcepack')
        return module.export_candidate(self.native,self.workspace,self.root/name,self.case)

    def test_default_export_refuses_dropped_original_gitattributes(self):
        before=self.native.tree_state(self.source)
        with self.assertRaisesRegex(ValueError,'candidate_source_roundtrip_bytes_modes_or_links_changed:debian/.gitattributes'):
            self.native.export_candidate(self.workspace,self.root/'default-export',self.case)
        self.assertEqual(self.native.tree_state(self.source),before)

    def test_preserves_original_metadata_rules_mode_and_complete_roundtrip(self):
        before=self.native.tree_state(self.source);result=self.export()
        restored=self.root/'new-export/source-package/roundtrip'
        self.assertEqual(self.native.tree_state(restored),before)
        self.assertEqual((restored/'debian/.gitattributes').read_bytes(),ATTRIBUTES)
        self.assertEqual((restored/'debian/.gitattributes').stat().st_mode&0o777,0o644)
        self.assertEqual((restored/'debian/rules').stat().st_mode&0o777,0o755)
        self.assertEqual(result['changed_paths'],['input/debian/rules'])
        self.assertEqual(result['source_tree_sha256'],self.native._digest(before))
        self.assertEqual(self.native.tree_state(self.source),before)
        self.assertEqual(result['target_builds'],0)
        command=json.loads((self.root/'new-export/sourcepack-build-command.json').read_bytes())
        self.assertIn('--tar-ignore='+PATTERN,command['argv'])
        self.assertEqual(command['native_source_sha256'],NATIVE_SHA)

    def test_normal_sample_without_filtered_metadata_is_still_exact(self):
        self.attributes.unlink();baseline=self.native._plain(self.workspace/'output/native-baseline.json')
        data=json.loads(baseline.read_bytes());data['source'].pop('debian/.gitattributes');self.native._save(baseline,data)
        result=self.export();self.assertEqual(result['changed_paths'],['input/debian/rules'])
        self.assertEqual(self.native.tree_state(self.root/'new-export/source-package/roundtrip'),self.native.tree_state(self.source))

    def test_immutable_original_change_is_refused(self):
        (self.workspace/'input/case.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'immutable_input_changed'):self.export()

    def test_bad_case_or_manifest_identity_is_refused(self):
        original=deepcopy(self.case);self.case['case_id']='other'
        with self.assertRaisesRegex(ValueError,'candidate_case_identity_mismatch'):self.export()
        self.case=original;(self.workspace/'work/repo/manifest.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'workspace_manifest_changed'):self.export()

    def test_unsafe_source_path_and_link_are_refused(self):
        unsafe=self.source/'C:unsafe';unsafe.write_text('not a portable path')
        with self.assertRaisesRegex(ValueError,'unsafe_archive_path'):self.export()
        unsafe.unlink();(self.source/'escape').symlink_to('../../outside')
        with self.assertRaisesRegex(ValueError,'archive_link_escape'):self.export()

    def test_workspace_overlap_and_existing_export_are_refused(self):
        module=importlib.import_module('tools.old_route_sourcepack')
        with self.assertRaisesRegex(ValueError,'export_workspace_overlap'):
            module.export_candidate(self.native,self.workspace,self.workspace/'nested',self.case)
        existing=self.root/'existing';existing.mkdir()
        with self.assertRaisesRegex(ValueError,'preserve_existing_workspace_or_export'):
            module.export_candidate(self.native,self.workspace,existing,self.case)

    def test_legal_marker_file_collision_is_preserved_by_another_literal(self):
        # A Debian-only file does not need an upstream quilt patch, allowing a
        # strict complete-tree assertion including all original .pc metadata.
        marker=self.source/'debian'/PATTERN;marker.write_text('must not be excluded\n')
        before=self.native.tree_state(self.source)
        self.export()
        self.assertEqual(self.native.tree_state(self.root/'new-export/source-package/roundtrip'),before)
        command=json.loads((self.root/'new-export/sourcepack-build-command.json').read_bytes())
        option=next(arg for arg in command['argv'] if arg.startswith('--tar-ignore='))
        pattern=option.split('=',1)[1]
        self.assertNotEqual(pattern,PATTERN)
        self.assertTrue(pattern.startswith(PATTERN))
        self.assertFalse(any(char in pattern for char in '*?[]/\\'))
        self.assertFalse(any(pattern in name.split('/') for name in before))
        module=importlib.import_module('tools.old_route_sourcepack')
        self.assertEqual(module._nonmatching_pattern(before),module._nonmatching_pattern(dict(reversed(list(before.items())))))

    def test_legal_marker_directory_and_numbered_collisions_are_preserved(self):
        marker=self.source/'debian'/PATTERN;marker.mkdir();(marker/'legal-file').write_text('preserved\n')
        (self.source/'debian'/(PATTERN+'1')).write_text('another legal basename\n')
        before=self.native.tree_state(self.source)
        self.export()
        self.assertEqual(self.native.tree_state(self.root/'new-export/source-package/roundtrip'),before)
        command=json.loads((self.root/'new-export/sourcepack-build-command.json').read_bytes())
        option=next(arg for arg in command['argv'] if arg.startswith('--tar-ignore='))
        pattern=option.split('=',1)[1]
        self.assertEqual(pattern,PATTERN+'2')
        self.assertFalse(any(pattern in name.split('/') for name in before))

    def test_quilt_bookkeeping_edits_still_refused(self):
        (self.source/'.pc').mkdir(exist_ok=True);(self.source/'.pc/applied-patches').write_text('Agent must not mutate bookkeeping')
        with self.assertRaisesRegex(ValueError,'candidate_quilt_bookkeeping_is_not_delivered_source'):self.export()

    def test_invalid_patch_does_not_bypass_roundtrip(self):
        (self.source/'debian/patches').mkdir()
        (self.source/'debian/patches/series').write_text('bad.patch\n')
        (self.source/'debian/patches/bad.patch').write_text('not a patch\n')
        with self.assertRaisesRegex(ValueError,'source_command_failed|candidate_source_roundtrip|candidate_patch_sequence_changed'):
            self.export()


if __name__=='__main__':unittest.main()
