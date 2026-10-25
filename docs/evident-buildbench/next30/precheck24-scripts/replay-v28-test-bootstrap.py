import pathlib,json,os,hashlib,unittest,subprocess,tarfile,io
W=pathlib.Path('/mnt/d/竞赛/build-bench');R=pathlib.Path((W/'tmp/replay-v28-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text());runner=pathlib.Path(os.environ.get('EVIDENT_PRACTICAL_RUNNER',str(R/'runner-practical-v1.py')));src=runner.read_text();a=src.index(" series=contract['original_platform']['series'];");b=src.index(' configpath=case/',a)
def read(p):return json.loads(pathlib.Path(p).read_text())
def sha(p):return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
templates={'noble':W/'测试结果/evident-next30-20261016T091107Z/digest-comparison-current-noble-arm64-buildconfig','jammy':pathlib.Path('/home/han/buildbench-alignment-cache/development-v1/cases/launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280/config/ubuntu-jammy-proposed-amd64-buildconfig')}
env={'read':read,'sha':sha,'TEMPLATES':templates,'pathlib':pathlib};exec('def profile(contract,item):\n'+src[a:b]+' return base,cfg,deltas\n',env)
class Bootstrap(unittest.TestCase):
 def test_x11_postinst_tool_is_preinstalled_in_borrowed_focal_profile(self):
  for key in ['cysignals-1d850c1b9cf7','libgnomecanvasmm2.6-0c2a97c67e7f']:
   with self.subTest(candidate=key):
    item=read(N/'candidates'/key/'selection.json');deps=read(item['verified_dependencies']['path']);helpers=next(x for x in deps if x['package']=='init-system-helpers');x11=next(x for x in deps if x['package']=='x11-common')
    script=subprocess.check_output(['dpkg-deb','--ctrl-tarfile',x11['path']]);tf=tarfile.open(fileobj=io.BytesIO(script));member=next(m for m in tf if m.name.lstrip('./')=='postinst');self.assertIn(b'update-rc.d',tf.extractfile(member).read());tf.close()
    provider=subprocess.check_output(['dpkg-deb','--fsys-tarfile',helpers['path']]);tf=tarfile.open(fileobj=io.BytesIO(provider));self.assertTrue(any(m.name.lstrip('./')=='usr/sbin/update-rc.d' for m in tf));tf.close()
    _,cfg,_=env['profile'](read(item['official_contract']['path']),item);preinstalled={token for line in cfg.decode().splitlines() if line.startswith('Preinstall:') for token in line.split()[1:]};self.assertIn('init-system-helpers',preinstalled,'x11-common postinst runs before normal dependency installation supplies update-rc.d')
 def test_locked_closure_and_official_expected_hash_are_not_modified(self):
  for item in read(R/'selection-freeze-v1.json'):
   with self.subTest(candidate=item['id']):
    contract=read(item['official_contract']['path']);_,cfg,_=env['profile'](contract,item);available={x['package'] for x in contract['dependencies']}
    for line in cfg.decode().splitlines():
     if line.startswith(('Preinstall:','Required:','VMinstall:')):self.assertTrue(set(line.split()[1:])<=available,(item['id'],line))
    self.assertEqual(sha(item['official_contract']['path']),item['official_contract']['sha256']);self.assertEqual(sha(item['dependency_lock']['path']),item['dependency_lock']['sha256'])
if __name__=='__main__':unittest.main()
