import os,pathlib,tempfile,unittest
from tools.evident_eval import failure_scene as f
class SceneContract(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=pathlib.Path(self.tmp.name);self.outer=self.base/'outer';self.inner=self.outer/'debootstraproot';(self.inner/'src').mkdir(parents=True)
 def step(self):return dict(root=str(self.inner),cwd='/src',argv=['ld','one.o'],program='/usr/bin/ld',kind='link_failure',context_complete=True,root_observed=True,fd_context='null')
 def test_R04_inner_root_mapped(self):
  (self.inner/'src/one.o').write_bytes(b'object')
  r=f.export_scene(self.outer,self.base/'out',[self.step()],{})
  self.assertEqual(r['status'],'retained');self.assertTrue((self.base/'out/rootfs/src/one.o').exists())
 def test_R05_missing_step_no_copy(self):
  (self.inner/'src/one.o').write_bytes(b'object')
  r=f.export_scene(self.outer,self.base/'out',[],{})
  self.assertFalse(r['complete']);self.assertEqual(r['bytes'],0)
 def test_R03_special_node_receipt(self):
  os.mkfifo(self.inner/'src/pipe')
  r=f.export_scene(self.outer,self.base/'out',[self.step()],{})
  self.assertFalse(r['complete']);self.assertEqual(r['failure']['path'],'src/pipe');self.assertEqual(r['failure']['type'],'fifo')
 def test_B01_canonical_identity(self):
  target=self.base/'build';target.write_text('fixture');link=self.base/'entry';link.symlink_to(target)
  identity=dict(path=str(target),sha256=f.sha(target))
  self.assertEqual(f.resolve_build_identity(str(link),identity)['canonical_argv0'],str(target))
 def test_R01_R02_virtual_policy_is_root_relative(self):
  (self.inner/'dev').mkdir();os.mkfifo(self.inner/'dev/device')
  (self.inner/'src/dev').mkdir();(self.inner/'src/dev/code').write_text('keep')
  r=f.export_scene(self.outer,self.base/'out',[self.step()],{'virtual_roots':['dev'],'virtual_policy':'obs-debootstrap-v1'})
  self.assertTrue(r['complete']);self.assertFalse((self.base/'out/rootfs/dev').exists());self.assertTrue((self.base/'out/rootfs/src/dev/code').exists())
 def test_R05_unknown_namespace(self):
  s=self.step();s['namespace_unknown']=True
  r=f.export_scene(self.outer,self.base/'out',[s],{})
  self.assertFalse(r['complete']);self.assertEqual(r['bytes'],0)
 def test_R07_quota_deadline_cancel(self):
  (self.inner/'src/large').write_bytes(b'x'*100)
  for n,options in enumerate((dict(quota=3),dict(seconds=0),dict(cancel=lambda:True))):
   r=f.export_scene(self.outer,self.base/str(n),[self.step()],{},**options)
   self.assertFalse(r['complete'])
 def test_B03_changed_identity(self):
  p=self.base/'entry';p.write_text('one');pin=dict(path=str(p),sha256=f.sha(p));p.write_text('two')
  with self.assertRaisesRegex(ValueError,'identity'):f.resolve_build_identity(str(p),pin)
 def test_B03_unknown_or_mismatched_image(self):
  p=self.base/'entry';p.write_text('one');known='sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641'
  for trusted,observed in ((known,None),(known,'sha256:'+'a'*64),('sha256:'+'b'*64,'sha256:'+'b'*64)):
   with self.subTest(trusted=trusted,observed=observed),self.assertRaisesRegex(ValueError,'image_identity'):
    f.resolve_build_identity(p,dict(path=str(p),sha256=f.sha(p),image=trusted),observed)
 def test_R04_nested_chroot_preserves_dot_directory(self):
  for name in ('.build','..name'):
   trace=f'10 chdir("/outer/{name}") = 0\n10 chroot("/outer") = 0\n10 execve("/usr/bin/ld", ["ld"], ["PATH=/bin"]) = 0\n10 exit_group(1) = ?\n'
   self.assertEqual(f.parse_trace(trace,'/','null')[0]['cwd'],'/'+name)
 def test_R05_clone_namespace_not_trusted(self):
  trace='10 clone(flags=CLONE_NEWNS) = 11\n11 chroot("'+str(self.inner)+'") = 0\n11 execve("/usr/bin/ld", ["ld"], ["PATH=/bin"]) = 0\n11 exit_group(1) = ?\n'
  steps=f.parse_trace(trace,'/','null');self.assertTrue(steps[0]['namespace_unknown'])
  r=f.export_scene(self.outer,self.base/'out',steps,{})
  self.assertFalse(r['complete'])
 def test_R11_stable_identity_ignores_only_observation(self):
  (self.inner/'src/one.o').write_bytes(b'object')
  r=f.export_scene(self.outer,self.base/'out',[self.step()],{'environment':'e','candidate_hash':'c'})
  import copy
  other=copy.deepcopy(r);other['steps'][0]['observed_pid']='999';other['capture_elapsed_seconds']=99
  other['root_binding']['observation_root']='/other/temp'
  other['steps'][0]['root']='/other/temp'
  other['steps'][0]['root_binding']['observation_root']='/other/temp'
  self.assertEqual(f.stable_scene_identity(r,r['steps'][0]),f.stable_scene_identity(other,other['steps'][0]))
  other['files'][0]['sha256']='bad'
  self.assertNotEqual(f.stable_scene_identity(r,r['steps'][0]),f.stable_scene_identity(other,other['steps'][0]))
 def test_R08_R11_identity_rejects_incomplete_and_mapping_changes(self):
  import copy
  (self.inner/'src/one.o').write_bytes(b'object')
  r=f.export_scene(self.outer,self.base/'out',[self.step()],{})
  for field,value in (('schema_version',2),('complete',False),('status','unavailable')):
   other=copy.deepcopy(r);other[field]=value
   with self.assertRaises(ValueError):f.stable_scene_identity(other,other['steps'][0])
  other=copy.deepcopy(r);other['steps'][0]['cwd']='/wrong'
  with self.assertRaisesRegex(ValueError,'binding'):f.stable_scene_identity(other,other['steps'][0])
  for field,value in (('virtual_policy','changed'),('environment','changed'),('build_entry',{'sha256':'changed'}),('excluded',[{'path':'changed'}])):
   other=copy.deepcopy(r);other[field]=value
   self.assertNotEqual(f.stable_scene_identity(r,r['steps'][0]),f.stable_scene_identity(other,other['steps'][0]))
  other=copy.deepcopy(r);other['steps'][0]['argv']=['ld','/different/one.o']
  self.assertNotEqual(f.stable_scene_identity(r,r['steps'][0]),f.stable_scene_identity(other,other['steps'][0]))
 def test_R03_socket_and_device_metadata(self):
  import socket,stat
  node=self.inner/'src/special'
  with socket.socket(socket.AF_UNIX) as sock:
   sock.bind(str(node))
   r=f.export_scene(self.outer,self.base/'socket',[self.step()],{})
   self.assertEqual(r['failure']['type'],'socket');self.assertFalse(r['complete'])
  node.unlink();os.mknod(node,stat.S_IFCHR|0o600,os.makedev(1,3))
  r=f.export_scene(self.outer,self.base/'device',[self.step()],{})
  self.assertEqual(r['failure']['type'],'device');self.assertEqual(r['failure']['rdev'],os.makedev(1,3));self.assertFalse(r['complete'])
 def test_R05_traversal_and_ambiguous_roots(self):
  for n,cwd in enumerate(('/../src','relative')):
   step=self.step();step['cwd']=cwd
   r=f.export_scene(self.outer,self.base/str(n),[step],{})
   self.assertFalse(r['complete']);self.assertEqual(r['bytes'],0)
  other=self.outer/'second';other.mkdir();step=self.step();step['root']=str(other);step['cwd']='/'
  r=f.export_scene(self.outer,self.base/'ambiguous',[self.step(),step],{})
  self.assertFalse(r['complete']);self.assertEqual(r['reason'],'ambiguous_process_roots');self.assertEqual(r['bytes'],0)
 def test_B07_same_process_reexec_count_explicit(self):
  trace='10 execve("/build", ["/build"], []) = 0\n10 execve("/build", ["/build"], []) = 0\n10 +++ exited with 7 +++\n'
  r=f.observe_build_launch(trace,dict(original_argv0='/build',canonical_argv0='/build'))
  self.assertEqual(r['build_starts'],1);self.assertEqual(r['entry_exec_count'],2);self.assertEqual(r['build_exit_code'],7)
 def test_R06_cycle_refused(self):
  (self.inner/'src/a').symlink_to('b');(self.inner/'src/b').symlink_to('a')
  r=f.export_scene(self.outer,self.base/'out',[self.step()],{})
  self.assertFalse(r['complete'])
 def test_R07_late_quota_and_permission_keep_partial_manifest(self):
  from unittest.mock import patch
  (self.inner/'src/a').write_bytes(b'a'*10);(self.inner/'src/b').write_bytes(b'b'*10)
  quota=f.export_scene(self.outer,self.base/'quota',[self.step()],{},quota=15)
  self.assertFalse(quota['complete']);self.assertEqual(quota['bytes'],10);self.assertEqual(len(quota['files']),1)
  original=pathlib.Path.open
  def denied(path,*args,**kwargs):
   if path==self.inner/'src/b':raise PermissionError('fixture_permission_denied')
   return original(path,*args,**kwargs)
  with patch.object(pathlib.Path,'open',denied):result=f.export_scene(self.outer,self.base/'denied',[self.step()],{})
  self.assertFalse(result['complete']);self.assertEqual(result['bytes'],10);self.assertIn('permission',result['reason'])
 def test_R08_input_changes_during_copy(self):
  path=self.inner/'src/large';path.write_bytes(b'a'*(2*1024*1024));checks=[0]
  def mutate():
   checks[0]+=1
   if checks[0]==10:path.write_bytes(b'b'*(2*1024*1024))
   return False
  result=f.export_scene(self.outer,self.base/'changed',[self.step()],{},cancel=mutate)
  self.assertFalse(result['complete']);self.assertEqual(result['reason'],'scene_input_changed')
 def test_R06_absolute_internal_and_escaping_links(self):
  (self.inner/'src/one.o').write_bytes(b'object');(self.inner/'src/absolute').symlink_to('/src/one.o')
  result=f.export_scene(self.outer,self.base/'valid',[self.step()],{});self.assertTrue(result['complete'])
  self.assertEqual(os.readlink(self.base/'valid/rootfs/src/absolute'),'/src/one.o')
  (self.inner/'src/escape').symlink_to('../../../outside')
  result=f.export_scene(self.outer,self.base/'invalid',[self.step()],{});self.assertFalse(result['complete'])
