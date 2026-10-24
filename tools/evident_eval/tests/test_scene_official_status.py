"""Real frozen official CLI classification, synthetic build/tracer only."""
import hashlib,json,pathlib,subprocess,sys,tempfile,types,unittest
from tools.evident_eval import failure_scene as f

class OfficialStatus(unittest.TestCase):
 def test_B04_B07_target_exit_reaches_real_classifier(self):
  fixture=pathlib.Path(__file__).parent/'fixtures/official_runtime'
  manifest=json.loads((fixture/'provenance.json').read_text())
  for path,digest in manifest['files'].items():self.assertEqual(hashlib.sha256((fixture/path).read_bytes()).hexdigest(),digest)
  sys.path.insert(0,str(fixture))
  from build_case import cli
  original=cli._evaluate_workspace
  try:
   for actual in (0,7,None):
    with self.subTest(target_exit=actual),tempfile.TemporaryDirectory() as tmp:
     base=pathlib.Path(tmp);root=base/'root';root.mkdir();out=base/'out';out.mkdir();expected=base/'expected';expected.mkdir()
     build=base/'build';build.write_text('#!/bin/sh\nexit '+str(actual or 0)+'\n');build.chmod(0o755)
     tracer=base/'tracer';tracer.write_text('#!/bin/sh\n'+('/usr/bin/strace "$@"\n' if actual is not None else '')+'exit 97\n');tracer.chmod(0o755)
     case=types.SimpleNamespace(case_id='synthetic',build=types.SimpleNamespace(architecture='amd64'))
     workspace=types.SimpleNamespace(root=root,build_root=root)
     class Backend:
      def run(self,*args):
       code=subprocess.run([str(build)],stdin=subprocess.DEVNULL,env={'PATH':'/usr/bin:/bin'}).returncode
       return cli.RunOutcome(code,0,False,None,(str(build),))
      def collect(self,*args):return cli._empty_artifact_outcome('fixture')
      def finished_marker(self,*args):return 'fixture-completed'
     expected_backend=Backend()
     expected_backend.run=lambda *args:cli.RunOutcome(actual,0,False,'target_exit_unobserved' if actual is None else None,(str(build),))
     before_diag=cli.DiagnosticsState('synthetic')
     baseline=original(types.SimpleNamespace(output_dir=expected,patch_file=None,case_root=base),case,workspace,cli._EvaluationState(),0,expected_backend,before_diag)
     cli._evaluate_workspace=original
     f.install_official_hooks(cli,dict(build_id='synthetic',build_entry=dict(path=str(build),sha256=f.sha(build))),[str(tracer)])
     after_diag=cli.DiagnosticsState('synthetic')
     result=cli._evaluate_workspace(types.SimpleNamespace(output_dir=out,patch_file=None,case_root=base),case,workspace,cli._EvaluationState(),0,Backend(),after_diag)
     self.assertEqual((result.build_exit_code,result.status,result.message),(baseline.build_exit_code,baseline.status,baseline.message))
     self.assertEqual(after_diag,before_diag)
     receipt=json.loads((out/'capture-launch.json').read_text());self.assertEqual(receipt['tracer_exit_code'],97);self.assertEqual(receipt['build_exit_code'],actual)
  finally:cli._evaluate_workspace=original;sys.path.remove(str(fixture))
