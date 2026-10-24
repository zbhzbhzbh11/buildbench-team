"""Exercise the official runtime overlay with a tiny failed linker, no case build."""
import json,os,pathlib,shutil,subprocess,tempfile,unittest
from tools.evident_eval.source import sha
from tools.evident_eval.tests import test_retained_diagnostics as retained

class CaptureLive(unittest.TestCase):
    def test_D01_official_overlay_exports_actual_failure_before_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            root=pathlib.Path(temp);fs=root/'root';(fs/'src').mkdir(parents=True);(root/'out').mkdir()
            retained.RetainedTests.add_binary(self,fs,'/usr/bin/ld')
            build=root/'build';build.write_text('#!/bin/sh\nexec chroot /work/root /usr/bin/ld /src/missing.o -o /src/output\n');build.chmod(0o755)
            script=root/'fixture.py'
            script.write_text('''import json,subprocess,types,sys
from pathlib import Path
sys.path.insert(0,'/code')
from tools.evident_eval.failure_scene import install_official_hooks, sha
out=Path('/work/out')
def evaluate(invocation,manifest,workspace):
    with (out/'build.log').open('wb') as log:
        result=subprocess.run(['/usr/bin/build'],stdout=log,stderr=log,stdin=subprocess.DEVNULL)
    return types.SimpleNamespace(build_exit_code=result.returncode)
cli=types.SimpleNamespace(_evaluate_workspace=evaluate)
tools=Path(sys.argv[1])
install_official_hooks(cli,dict(origin='baseline',candidate_hash='fixture-candidate',build_id='fixture-build',environment='fixture-env',build_entry=dict(path='/usr/bin/build',sha256=sha(Path('/usr/bin/build')))),
    [str(tools/'loader'),'--library-path',str(tools/'lib'),str(tools/'bin/strace')])
result=cli._evaluate_workspace(types.SimpleNamespace(output_dir=out),
    types.SimpleNamespace(case_id='fixture-capture',build=types.SimpleNamespace(architecture='amd64')),
    types.SimpleNamespace(root=Path('/work'),build_root=Path('/work/root')))
assert result.build_exit_code != 0
''')
            code=pathlib.Path(__file__).resolve().parents[3];tools=pathlib.Path(os.environ['EVIDENT_NATIVE_TOOLS'])
            image=os.environ['EVIDENT_DIAGNOSTIC_IMAGE']
            command=['docker','--host',os.environ['DOCKER_HOST'],'run','--rm','--pull=never','--network=none',
                '--privileged','--cpus=2','--memory=512m','--pids-limit=64',
                '-v',str(root)+':/work','-v',str(build)+':/usr/bin/build:ro',
                '-v',str(code)+':/code:ro','-v',str(tools)+':'+str(tools)+':ro',
                '--entrypoint','python3',image,'/work/fixture.py',str(tools)]
            p=subprocess.run(command,capture_output=True,text=True,timeout=30)
            self.assertEqual(p.returncode,0,p.stdout+p.stderr)
            scene=root/'out/failure-scene';receipt=json.loads((scene/'diagnostic-scene.json').read_text())
            self.assertEqual(receipt['status'],'retained',receipt);self.assertTrue(receipt['complete'])
            self.assertTrue(any(s['kind']=='link_failure' and '/src/missing.o' in s['argv'] for s in receipt['steps']))
            self.assertTrue(all(s['context_complete'] and s['fd_context']=='null' for s in receipt['steps']),str(receipt['steps'])+(root/'out/exec-trace.log').read_text()[-15000:])
            self.assertTrue((root/'out/exec-trace.log').is_file())
            for entry in receipt['files']:
                if 'sha256' in entry:self.assertEqual(sha(scene/'rootfs'/entry['path']),entry['sha256'])
            self.assertFalse((fs/'src/output').exists())

