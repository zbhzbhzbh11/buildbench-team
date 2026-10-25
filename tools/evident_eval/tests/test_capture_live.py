"""Fixed ARM runtime, real pinned CLI, one synthetic target; no official case."""
import json,os,pathlib,subprocess,tempfile,unittest,uuid
from tools.evident_eval import official
from tools.evident_eval.child_environment import child_environment

SCRIPT=r'''
import hashlib,json,pathlib,shutil,sys,time,types
sys.path.insert(0,'/code');sys.path.insert(0,'/code/tools/evident_eval/tests/fixtures/official_runtime')
from build_case import cli
from build_case.workspace import Workspace
from build_case.manifest import BuildSettings
from tools.evident_eval.failure_scene import install_official_hooks
root=pathlib.Path('/work');out=root/'out';out.mkdir();(root/'fs').mkdir();(root/'x.spec').write_text('# synthetic')
build=root/'build';build.write_text('#!/bin/sh\nsleep 2\n/bin/false\nexit 7\n');build.chmod(0o755)
identity=dict(build_id='synthetic-capture',case_id='fixture-capture',candidate_hash='c',environment='e',origin='baseline',image=sys.argv[1],build_entry={'path':str(build),'sha256':hashlib.sha256(build.read_bytes()).hexdigest()})
capture=install_official_hooks(cli,identity,['/tools/loader','--library-path','/tools/lib','/tools/bin/strace'])
case=types.SimpleNamespace(case_id='fixture-capture',package_type='rpm',build=BuildSettings(root/'x.spec',root/'conf',(),'aarch64',30,1,'chroot'))
backend=cli.make_obs_rpm_adapter(preflight=lambda:None,run=lambda *args:cli.run_build(*args,executable=build),collect=lambda *args:cli._empty_artifact_outcome('synthetic'),cleanup=lambda *args:None)
result=cli._evaluate_workspace(types.SimpleNamespace(case_root=root,output_dir=out,patch_file=None),case,Workspace(root,root/'fs'),cli._EvaluationState(),time.monotonic(),backend,cli.DiagnosticsState('fixture-capture'))
assert (out/'failure-scene/diagnostic-scene.json').is_file()
shutil.rmtree(root/'fs')
(out/'actual.json').write_text(json.dumps(dict(exit=result.build_exit_code,outcome=capture.outcome,trace=capture.trace_snapshot)))
'''

class CaptureLive(unittest.TestCase):
    def test_official_overlay_retains_partial_failure_before_cleanup(self):
        with tempfile.TemporaryDirectory(prefix='t5-live-') as tmp:
            root=pathlib.Path(tmp);script=root/'main.py'
            script.write_text('if __name__=="__main__":\n'+''.join('    '+line+'\n' for line in SCRIPT.splitlines()))
            code=pathlib.Path(__file__).resolve().parents[3]
            tools=pathlib.Path(os.environ.get('EVIDENT_NATIVE_TOOLS','/opt/buildbench-official10/offline-checks/investigation2-20261023/native-tools-v2'))
            name='evident-t5-live-'+uuid.uuid4().hex
            docker=['docker','--host',official.SOCKET]
            command=[*docker,'run','--rm','--pull=never','--network=none','--privileged','--name',name,'--cpus=2','--memory=8g','--pids-limit=512',
                '-v',str(root)+':/work','-v',str(code)+':/code:ro','-v',str(tools)+':/tools:ro',
                '--entrypoint','/usr/bin/python3',official.IMAGE,'-B','/work/main.py',official.IMAGE]
            try:result=subprocess.run(command,env=child_environment(),capture_output=True,text=True,timeout=60)
            finally:
                clean=subprocess.run([*docker,'rm','-f',name],env=child_environment(),capture_output=True,text=True,timeout=10)
                self.assertTrue(clean.returncode==0 or 'No such container' in clean.stderr,clean.stderr)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            actual=json.loads((root/'out/actual.json').read_text());scene=json.loads((root/'out/failure-scene/diagnostic-scene.json').read_text())
            self.assertEqual(actual['exit'],7);self.assertEqual(actual['outcome']['exit_code'],7)
            observer=actual['outcome']['observer'];self.assertEqual(observer['status'],'attached',observer)
            self.assertEqual(observer['initial_cwd'],'unknown');self.assertEqual(observer['initial_root'],'unknown')
            self.assertFalse(scene['replay_context_complete']);self.assertFalse(scene['cache_eligible'])
            self.assertIn('attach_early_event_gap',scene['missing_context']);self.assertFalse((root/'fs').exists())
            if os.environ.get('EVIDENT_ACCEPTANCE_DIR'):
                evidence=pathlib.Path(os.environ['EVIDENT_ACCEPTANCE_DIR']);evidence.mkdir(parents=True,exist_ok=True)
                (evidence/'T5-capture-live.json').write_text(json.dumps({'actual':actual,'scene':scene,'stderr':result.stderr},indent=2))