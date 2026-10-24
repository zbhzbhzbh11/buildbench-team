import ast,hashlib,json,os,pathlib,subprocess,tempfile,types,unittest
from tools.evident_eval import failure_scene as f
from tools.evident_eval.tests import test_retained_diagnostics as retained
class RuntimeContract(unittest.TestCase):
 def test_B06_post_build_audit_failure_preserves_result_and_exception(self):
  from unittest.mock import patch
  for raises in (False,True):
   with self.subTest(raises=raises),tempfile.TemporaryDirectory() as tmp:
    base=pathlib.Path(tmp);out=base/'out';out.mkdir();root=base/'root';root.mkdir();phase=[False]
    expected=RuntimeError('original build failure');result=types.SimpleNamespace(build_exit_code=7)
    def evaluate(*args):
     phase[0]=True
     if raises:raise expected
     return result
    cli=types.SimpleNamespace(_evaluate_workspace=evaluate);f.install_official_hooks(cli,dict(build_id='request'),[])
    original=f.save
    def save(path,value):
     if phase[0]:raise OSError('audit disk full')
     return original(path,value)
    with patch.object(f,'save',side_effect=save):
     if raises:
      with self.assertRaises(RuntimeError) as caught:cli._evaluate_workspace(types.SimpleNamespace(output_dir=out),None,types.SimpleNamespace(root=root,build_root=root))
      self.assertIs(caught.exception,expected)
     else:self.assertIs(cli._evaluate_workspace(types.SimpleNamespace(output_dir=out),None,types.SimpleNamespace(root=root,build_root=root)),result)
 def test_B07_missing_conflicting_persisted_identity_and_missing_tracer(self):
  with tempfile.TemporaryDirectory() as tmp:
   base=pathlib.Path(tmp);out=base/'out';out.mkdir();root=base/'root';root.mkdir()
   build=base/'build';marker=base/'starts';build.write_text('#!/bin/sh\necho start >> '+str(marker)+'\n');build.chmod(0o755)
   invocation=types.SimpleNamespace(output_dir=out);workspace=types.SimpleNamespace(root=root,build_root=root)
   pin=dict(path=str(build),sha256=f.sha(build))
   def evaluate(*args):return subprocess.run([str(build)])
   cli=types.SimpleNamespace(_evaluate_workspace=evaluate)
   f.install_official_hooks(cli,dict(build_entry=pin),['/nonexistent/tracer'])
   with self.assertRaisesRegex(ValueError,'id_missing'):cli._evaluate_workspace(invocation,None,workspace)
   self.assertFalse((out/'capture-launch.json').exists())
   identity=dict(build_id='request-a',build_entry=pin)
   cli=types.SimpleNamespace(_evaluate_workspace=evaluate);f.install_official_hooks(cli,identity,['/nonexistent/tracer'])
   with self.assertRaises(FileNotFoundError):cli._evaluate_workspace(invocation,None,workspace)
   self.assertFalse(marker.exists());receipt=json.loads((out/'capture-launch.json').read_text())
   self.assertEqual(receipt['request_id'],'request-a');self.assertEqual(receipt['state'],'unknown');self.assertIsNone(receipt['build_starts'])
   other=base/'other';other.mkdir()
   with self.assertRaisesRegex(ValueError,'conflict_or_reentry'):cli._evaluate_workspace(types.SimpleNamespace(output_dir=other),None,workspace)
   cli=types.SimpleNamespace(_evaluate_workspace=evaluate);f.install_official_hooks(cli,identity,['/nonexistent/tracer'])
   with self.assertRaisesRegex(ValueError,'persisted_reentry'):cli._evaluate_workspace(invocation,None,workspace)
   self.assertFalse(marker.exists())
 def test_R09_R10_capture_export_isolation_feedback(self):
  from tools.evident_eval.retained_diagnostics import RetainedDiagnostics
  for kind in ('link_failure','test_crash'):
   with self.subTest(kind=kind),tempfile.TemporaryDirectory() as tmp:
    base=pathlib.Path(tmp);root=base/'root';(root/'work').mkdir(parents=True);out=base/'out';out.mkdir()
    if kind=='link_failure':
     retained.RetainedTests.add_binary(self,root,'/usr/bin/ld');(root/'work/input.o').write_text('not an object $')
     (root/'toolchain').mkdir();(root/'usr/bin/ld').rename(root/'toolchain/ld-real');(root/'usr/bin/ld').symlink_to('/toolchain/ld-real')
     command='/usr/bin/ld /work/input.o -o /work/output'
    else:
     source=root/'work/crash.c';source.write_text('int fault(void){volatile int *p=0;return *p;} int main(void){return fault();}')
     subprocess.run(['gcc','-O0','-g',str(source),'-o',str(root/'work/crash')],check=True)
     retained.RetainedTests.add_binary(self,root,'/bin/true');command='/work/crash'
    before={str(p.relative_to(root)):f.sha(p) for p in root.rglob('*') if p.is_file() and not p.is_symlink()}
    build=base/'build';build.write_text('#!/bin/sh\nexec /usr/sbin/chroot '+str(root)+' '+command+'\n');build.chmod(0o755)
    def evaluate(*args):
     with (out/'build.log').open('wb') as log:
      run=subprocess.run([str(build)],stdin=subprocess.DEVNULL,stdout=log,stderr=log,env={'PATH':'/usr/bin:/bin','LANG':'C'})
     return types.SimpleNamespace(build_exit_code=run.returncode)
    cli=types.SimpleNamespace(_evaluate_workspace=evaluate)
    f.install_official_hooks(cli,dict(build_id='synthetic-'+kind,origin='baseline',candidate_hash='c',environment='e',build_entry=dict(path=str(build),sha256=f.sha(build))),['/usr/bin/strace'])
    cli._evaluate_workspace(types.SimpleNamespace(output_dir=out),types.SimpleNamespace(case_id='synthetic',build=types.SimpleNamespace(architecture='amd64')),types.SimpleNamespace(root=base,build_root=root))
    scene=out/'failure-scene/diagnostic-scene.json';meta=json.loads(scene.read_text());self.assertTrue(meta['complete'],meta)
    host=RetainedDiagnostics(out/'diagnostics',pathlib.Path(os.environ['EVIDENT_NATIVE_TOOLS']),'e');host.register(scene)
    step=host.capabilities()['steps'][0];result=host.request(dict(kind=kind,step_id=step['step_id']),900)
    self.assertEqual(result['status'],'observed',result);self.assertEqual(result['reproduction_status'],'reproduced',result)
    log=pathlib.Path(result['log_path']).read_text();self.assertEqual(f.sha(pathlib.Path(result['log_path'])),result['log_sha256'])
    if kind=='test_crash':self.assertIn('fault',log);self.assertIn('SIGSEGV',log)
    self.assertEqual(before,{str(p.relative_to(root)):f.sha(p) for p in root.rglob('*') if p.is_file() and not p.is_symlink()})
    # The agent indexes the exact host feedback log and resolves its reference.
    import sys
    sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[3]/'agents/evident-buildbench'))
    from src.investigation import Investigation
    state=Investigation(out/'agent-feedback','synthetic','c');ref=state.index_file(pathlib.Path(result['log_path']),'c','diagnostic_log')
    self.assertEqual(state.reference(ref)['sha256'],result['log_sha256'])
    if os.environ.get('EVIDENT_ACCEPTANCE_DIR'):
     evidence=pathlib.Path(os.environ['EVIDENT_ACCEPTANCE_DIR']);evidence.mkdir(parents=True,exist_ok=True)
     (evidence/(kind+'.json')).write_text(json.dumps(dict(scene=meta,diagnostic=result,agent_reference=ref,source_unchanged=True),indent=2))
     (evidence/(kind+'.log')).write_text(log)
 def test_B04_B07_tracer_failure_unknown_never_restarts(self):
  for launch in (False,True):
   with self.subTest(after_target_start=launch),tempfile.TemporaryDirectory() as tmp:
    base=pathlib.Path(tmp);out=base/'out';out.mkdir();root=base/'root';root.mkdir()
    marker=base/'starts';build=base/'build';build.write_text('#!/bin/sh\necho start >> '+str(marker)+'\nexit 7\n');build.chmod(0o755)
    tracer=base/'tracer';tracer.write_text('#!/usr/bin/python3\nimport sys,subprocess\na=sys.argv[1:]\n'+("subprocess.run(a[a.index('-o')+2:])\n" if launch else '')+'sys.exit(97)\n');tracer.chmod(0o755)
    def evaluate(invocation,manifest,workspace):
     return types.SimpleNamespace(build_exit_code=subprocess.run([str(build)]).returncode)
    cli=types.SimpleNamespace(_evaluate_workspace=evaluate);identity=dict(build_id='fixed-request',build_entry=dict(path=str(build),sha256=f.sha(build)))
    f.install_official_hooks(cli,identity,[str(tracer)])
    invocation=types.SimpleNamespace(output_dir=out);manifest=types.SimpleNamespace(case_id='fixture',build=types.SimpleNamespace(architecture='amd64'));workspace=types.SimpleNamespace(root=root,build_root=root)
    result=cli._evaluate_workspace(invocation,manifest,workspace)
    self.assertIsNone(result.build_exit_code)
    receipt=json.loads((out/'capture-launch.json').read_text());self.assertEqual(receipt['tracer_exit_code'],97);self.assertEqual(receipt['state'],'unknown');self.assertIsNone(receipt['build_starts'])
    self.assertEqual(marker.read_text().splitlines() if marker.exists() else [],['start'] if launch else [])
    with self.assertRaisesRegex(ValueError,'reentry'):cli._evaluate_workspace(invocation,manifest,workspace)
    self.assertEqual(marker.read_text().splitlines() if marker.exists() else [],['start'] if launch else [])
    scene=json.loads((out/'failure-scene/diagnostic-scene.json').read_text());self.assertFalse(scene['complete']);self.assertEqual(scene['bytes'],0)
 def test_B03_B07_missing_identity_and_wrong_entry(self):
  with tempfile.TemporaryDirectory() as tmp:
   base=pathlib.Path(tmp);out=base/'out';out.mkdir();target=base/'trusted';target.write_text('trusted')
   marker=base/'bad-start';evil=base/'evil';evil.write_text('#!/bin/sh\ntouch '+str(marker));evil.chmod(0o755)
   def evaluate(*args):return subprocess.run([str(evil)])
   cli=types.SimpleNamespace(_evaluate_workspace=evaluate)
   f.install_official_hooks(cli,dict(build_id='id',build_entry=dict(path=str(target),sha256=f.sha(target))),['/usr/bin/strace'])
   with self.assertRaisesRegex(ValueError,'identity'):cli._evaluate_workspace(types.SimpleNamespace(output_dir=out),None,types.SimpleNamespace(build_root=base))
   self.assertFalse(marker.exists())
 def test_B01_B02_B07_real_runner_trace_nested_root(self):
  source=pathlib.Path(__file__).parent/'fixtures/official_runner.py.txt'
  tree=ast.parse(source.read_text());names={'build_command','_resolved','effective_vm_type'}
  selected=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names]
  scope=dict(Path=pathlib.Path,os=os,Manifest=object,Workspace=object)
  exec(compile(ast.Module(body=selected,type_ignores=[]),str(source),'exec'),scope)
  with tempfile.TemporaryDirectory() as tmp:
   base=pathlib.Path(tmp);outer=base/'outer';inner=outer/'debootstraproot';(inner/'src').mkdir(parents=True)
   retained.RetainedTests.add_binary(self,inner,'/usr/bin/ld')
   (inner/'dev').mkdir();os.mkfifo(inner/'dev/fifo')
   build=base/'canonical-build';counter=base/'starts'
   build.write_text('#!/bin/sh\necho start >> '+str(counter)+'\nexec chroot '+str(inner)+' /usr/bin/ld /src/absent.o -o /src/out\n');build.chmod(0o755)
   link=base/'build';link.symlink_to(build);(base/'case.spec').write_text('fixture')
   workspace=types.SimpleNamespace(root=base,build_root=outer)
   manifest=types.SimpleNamespace(case_id='synthetic',build=types.SimpleNamespace(recipe=base/'case.spec',dependency_dirs=[],vm_type='chroot',architecture='amd64',buildconfig=base/'case.spec',jobs=1,build_flavor=None))
   for n,entry in enumerate((link,build)):
    out=base/str(n);out.mkdir();command=scope['build_command'](manifest,base,workspace,out/'build.log',entry)
    self.assertEqual(command[0],str(build))
    def evaluate(invocation,manifest,workspace):
     with (out/'build.log').open('wb') as log:
      result=subprocess.run(command,stdout=log,stderr=log,stdin=subprocess.DEVNULL,env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LANG':'C'})
     return types.SimpleNamespace(build_exit_code=result.returncode)
    cli=types.SimpleNamespace(_evaluate_workspace=evaluate)
    identity=dict(build_id='fixture-'+str(n),origin='baseline',candidate_hash='c',environment='e',build_entry=dict(path=str(build),sha256=f.sha(build)))
    f.install_official_hooks(cli,identity,['/usr/bin/strace'])
    invocation=types.SimpleNamespace(output_dir=out)
    result=cli._evaluate_workspace(invocation,manifest,workspace)
    self.assertNotEqual(result.build_exit_code,0)
    receipt=json.loads((out/'failure-scene/diagnostic-scene.json').read_text())
    self.assertTrue(receipt['complete'],str(receipt)+'\n'+(out/'build.log').read_text()+'\n'+(out/'exec-trace.log').read_text()[-5000:] if (out/'exec-trace.log').exists() else str(receipt)+'\n'+(out/'build.log').read_text());self.assertTrue(receipt['steps']);self.assertTrue(receipt['excluded'])
    with self.assertRaisesRegex(ValueError,'reentry'):cli._evaluate_workspace(invocation,manifest,workspace)
   self.assertEqual(counter.read_text().splitlines(),['start','start'])

