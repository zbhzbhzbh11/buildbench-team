import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from tools.evident_eval.failure_scene import export_scene
from tools.evident_eval.retained_diagnostics import RetainedDiagnostics
from unittest.mock import patch


class RetainedTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.tools=Path(os.environ['EVIDENT_NATIVE_TOOLS'])
        self.assertTrue((self.tools/'pins.json').is_file(),'frozen debugger toolchain unavailable')

    def add_binary(self,root,program):
        target=root/str(program).lstrip('/');target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(Path(program).resolve(),target)
        out=subprocess.check_output(['ldd',str(program)],text=True)
        import re
        for lib in re.findall(r'(/[^\s()]+)',out):
            src=Path(lib)
            if not src.is_file():continue
            dest=root/lib.lstrip('/');dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src.resolve(),dest)

    def test_D11_D19_native_retained_stack(self):
        fs=self.root/'root';(fs/'work').mkdir(parents=True)
        source=fs/'work/crash.c';source.write_text('int fault(void){volatile int *p=0;return *p;} int main(void){return fault();}\n')
        subprocess.run(['gcc','-O0','-g',str(source),'-o',str(fs/'work/crash')],check=True)
        self.add_binary(fs,'/bin/true')
        step=dict(argv=['/work/crash'],program='/work/crash',cwd='/work',root=str(fs),kind='test_crash',context_complete=True,root_observed=True,fd_context='null',environment_values={'PATH':'/usr/bin:/bin','HOME':'/tmp','LANG':'C'})
        export_scene(fs,self.root/'scene',[step],dict(origin='baseline',candidate_hash='c',case_id='c',build_id='b',environment='e',target='amd64'))
        host=RetainedDiagnostics(self.root/'diagnostics',self.tools,'e')
        host.register(self.root/'scene/diagnostic-scene.json')
        result=host.request(dict(kind='test_crash',step_id='b:failure-1'),900)
        self.assertEqual(result['status'],'observed',str(result)+'\n'+Path(result['log_path']).read_text())
        self.assertEqual(result['reproduction_status'],'reproduced',Path(result['log_path']).read_text())
        self.assertIn('fault',Path(result['log_path']).read_text())
        self.assertTrue(host.request(dict(kind='test_crash',step_id='b:failure-1'),900)['cache_hit'])
        # A second complete export has different observation identifiers, identical inputs.
        second_step=dict(step,observed_pid='new-fixture-pid',namespace_id='new-fixture-namespace')
        second=self.root/'scene-second'
        export_scene(fs,second,[second_step],dict(origin='baseline',candidate_hash='c',case_id='c',build_id='b2',environment='e',target='amd64'))
        host.register(second/'diagnostic-scene.json')
        reused=host.request(dict(kind='test_crash',step_id='b2:failure-1'),900)
        self.assertTrue(reused['cache_hit'],reused);self.assertEqual(reused['real_diagnostic_runs'],0)
        self.assertEqual(reused['observation_receipt'],str(second/'diagnostic-scene.json'))
        self.assertEqual(host.state['runs'],1)

    def link_host(self,program='/bin/false',mutable=()):
        fs=self.root/'root';(fs/'work').mkdir(parents=True);(fs/'tmp').mkdir()
        self.add_binary(fs,'/bin/false')
        (fs/'work/input.o').write_bytes(b'original')
        (fs/'work/link.o').symlink_to('input.o')
        step=dict(argv=[program],program=program,cwd='/work',root=str(fs),kind='link_failure',
            context_complete=True,root_observed=True,fd_context='null',environment_values={'PATH':'/usr/bin:/bin'},mutable_paths=list(mutable))
        export_scene(fs,self.root/'scene',[step],dict(origin='baseline',candidate_hash='c',case_id='c',build_id='b',environment='e',target='amd64'))
        host=RetainedDiagnostics(self.root/'diagnostics',self.tools,'e');host.register(self.root/'scene/diagnostic-scene.json')
        return host

    def test_D20_failed_launch_is_never_link_reproduction(self):
        host=self.link_host('/absent/ld')
        result=host.request(dict(kind='link_failure',step_id='b:failure-1'),900)
        self.assertEqual(result['status'],'unavailable')
        self.assertEqual(result['reproduction_status'],'unknown')
        self.assertEqual(host.state['runs'],0)

    def test_D14_wrong_program_architecture_does_not_launch_or_match_cache(self):
        host=self.link_host();receipt=self.root/'scene/diagnostic-scene.json';meta=json.loads(receipt.read_text())
        meta['target']='arm64';receipt.write_text(json.dumps(meta))
        other=RetainedDiagnostics(self.root/'wrong-arch',self.tools,'e');other.register(receipt)
        self.assertEqual(other.capabilities()['status'],'unavailable')
        self.assertIn('program_architecture_mismatch',json.dumps(other.capabilities()))

    def test_D10_actual_linker_uses_retained_arguments_and_signature(self):
        fs=self.root/'root';(fs/'work').mkdir(parents=True);(fs/'tmp').mkdir()
        self.add_binary(fs,'/usr/bin/ld')
        (fs/'work/object.o').write_text('not a valid object file $')
        step=dict(argv=['/usr/bin/ld','/work/object.o','-o','/work/lib.so'],program='/usr/bin/ld',cwd='/work',root=str(fs),
            kind='link_failure',context_complete=True,root_observed=True,fd_context='null',environment_values={'PATH':'/usr/bin:/bin','LANG':'C'},expected_signatures=['file format not recognized'])
        export_scene(fs,self.root/'scene',[step],dict(origin='baseline',candidate_hash='c',case_id='c',build_id='b',environment='e',target='amd64'))
        host=RetainedDiagnostics(self.root/'diagnostics',self.tools,'e');host.register(self.root/'scene/diagnostic-scene.json')
        result=host.request(dict(kind='link_failure',step_id='b:failure-1'),900)
        self.assertEqual(result['status'],'observed',result)
        self.assertEqual(result['reproduction_status'],'reproduced',Path(result['log_path']).read_text())
        self.assertEqual(result['actual_argv'],step['argv']);self.assertEqual(result['candidate_hash'],'c')

    def test_D29_D30_mutable_change_allowed_immutable_link_rejected(self):
        host=self.link_host(mutable=['work/input.o'])
        def execute(argv,active,limits,*args):
            (active/'work/input.o').write_bytes(b'changed')
            (limits['output']/'process.log').write_text('Program received signal SIGSEGV')
            return dict(status='observed',reason=None,exit_code=0)
        with patch('tools.evident_eval.isolated_templates.run_isolated_tree',side_effect=execute):
            a=host.request(dict(kind='link_failure',step_id='b:failure-1'),900)
        self.assertNotEqual(a.get('reason'),'context_mismatch');self.assertEqual(len(a['changes']),1)
        self.assertEqual((self.root/'scene/rootfs/work/input.o').read_bytes(),b'original')
        host.state['cache'].clear()
        def bad(argv,active,limits,*args):
            (active/'work/link.o').unlink();(active/'work/link.o').symlink_to('/wrong')
            (limits['output']/'process.log').write_text('')
            return dict(status='observed',reason=None,exit_code=0)
        with patch('tools.evident_eval.isolated_templates.run_isolated_tree',side_effect=bad):
            b=host.request(dict(kind='link_failure',step_id='b:failure-1'),900)
        self.assertEqual(b['reason'],'context_mismatch');self.assertEqual(b['reproduction_status'],'unknown')

    def test_D28_receipts_plus_active_copy_share_quota(self):
        host=self.link_host();meta=json.loads((self.root/'scene/diagnostic-scene.json').read_text())
        host.quota=meta['bytes']+1
        result=host.request(dict(kind='link_failure',step_id='b:failure-1'),900)
        self.assertEqual(result['reason'],'scene_quota_exceeded');self.assertEqual(result['real_diagnostic_runs'],0)

    def test_I03_added_input_prevents_cache_even_when_listed_hashes_match(self):
        host=self.link_host()
        (self.root/'scene/rootfs/work/new.conf').write_text('different configuration')
        result=host.request(dict(kind='link_failure',step_id='b:failure-1'),900)
        self.assertEqual(result['reason'],'undeclared_input');self.assertEqual(host.state['runs'],0)

    def test_D20_stdin_context_missing_is_unavailable(self):
        host=self.link_host()
        receipt=self.root/'scene/diagnostic-scene.json';data=json.loads(receipt.read_text())
        data['steps'][0].pop('fd_context');receipt.write_text(json.dumps(data))
        other=RetainedDiagnostics(self.root/'other',self.tools,'e');other.register(receipt)
        self.assertEqual(other.capabilities()['status'],'unavailable')
        self.assertIn('descriptor_context_not_supported',json.dumps(other.capabilities()))

    def test_D20_nonroot_owner_is_restored_in_active_copy(self):
        host=self.link_host(mutable=['work/input.o'])
        receipt=self.root/'scene/diagnostic-scene.json';data=json.loads(receipt.read_text())
        for entry in data['files']:
            if entry['path']=='work/input.o':entry.update(uid=1234,gid=1234)
        receipt.write_text(json.dumps(data));host.scenes.clear();host.register(receipt)
        seen=[]
        def execute(argv,active,limits,*args):
            seen.append((active/'work/input.o').stat().st_uid)
            (limits['output']/'process.log').write_text('')
            return dict(status='observed',reason=None,exit_code=0)
        with patch('tools.evident_eval.isolated_templates.run_isolated_tree',side_effect=execute):host.request(dict(kind='link_failure',step_id='b:failure-1'),900)
        self.assertEqual(seen,[1234])

    def test_D13_total_deadline_includes_preparation_and_final_cleanup(self):
        import time
        host=self.link_host();host.max_seconds=.3
        def stuck(request,remaining,cancel):
            host.state['runs']+=1
            try:time.sleep(3)
            finally:time.sleep(.03)  # bounded executor/container cleanup
        start=time.monotonic()
        with patch.object(host,'_request',side_effect=stuck):
            result=host.request(dict(kind='link_failure',step_id='b:failure-1'),900)
        self.assertEqual(result['status'],'timed_out');self.assertEqual(result['real_diagnostic_runs'],1)
        self.assertLess(time.monotonic()-start,.4)
        self.assertGreaterEqual(result['request_elapsed_seconds'],.25)

    def test_cancel_before_prepare_keeps_scene_and_launch_count(self):
        host=self.link_host()
        before=(self.root/'scene/rootfs/work/input.o').read_bytes()
        result=host.request(dict(kind='link_failure',step_id='b:failure-1'),900,cancel=lambda:True)
        self.assertEqual(result['status'],'cancelled')
        self.assertEqual(host.state['runs'],0)
        self.assertEqual((self.root/'scene/rootfs/work/input.o').read_bytes(),before)

    def test_D07_missing_tools_are_capability_gaps_without_launch(self):
        host=self.link_host();kit=self.root/'missing-kit';kit.mkdir();host.tools=kit
        for pins,reason in ((None,'tool_manifest_unavailable'),({str(kit/'gdb'):'0'*64},'tool_unavailable')):
            if pins is not None:(kit/'pins.json').write_text(json.dumps(pins))
            self.assertEqual(host.capabilities()['reason'],reason)
            result=host.request(dict(kind='link_failure',step_id='b:failure-1'),900)
            self.assertEqual(result['status'],'unavailable');self.assertEqual(result['reason'],reason)
            self.assertEqual(host.state['runs'],0)
        with patch('tools.evident_eval.retained_diagnostics.shutil.which',return_value=None):
            self.assertEqual(host.capabilities()['reason'],'isolation_unavailable')

    def test_cancel_reaches_real_isolated_executor_and_cleans_copy(self):
        host=self.link_host()
        result=host.request(dict(kind='link_failure',step_id='b:failure-1'),900,cancel=lambda:host.state['runs']>0)
        self.assertEqual(result['status'],'cancelled',result)
        self.assertEqual(result['real_diagnostic_runs'],1)
        self.assertEqual(list(host.output.rglob('rootfs')),[])
        self.assertEqual((self.root/'scene/rootfs/work/input.o').read_bytes(),b'original')


if __name__=='__main__':unittest.main()

