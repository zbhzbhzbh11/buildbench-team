import json,os,subprocess,tempfile,unittest
from pathlib import Path
from tools.evident_eval.isolated_templates import run_isolated_tree


class CgroupTests(unittest.TestCase):
    def test_D23_real_descendant_memory_and_process_limits_and_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            script='''import subprocess,time,json,os
children=[]
try:
 for n in range(40):
  try:children.append(subprocess.Popen(['sleep','10']))
  except OSError:break
 print('pids_started',len(children),flush=True)
 assert 0<len(children)<40
finally:
 for p in children:p.kill();p.wait()
a=subprocess.Popen(['python3','-c','x=bytearray(44*1024**2);x[::4096]=b"x"*(len(x)//4096); import time;time.sleep(2)'])
b=subprocess.Popen(['python3','-c','x=bytearray(44*1024**2);x[::4096]=b"x"*(len(x)//4096); import time;time.sleep(2)'])
time.sleep(.5)
from pathlib import Path
cg=Path('/sys/fs/cgroup')
maximum=(cg/'memory.max').read_text().strip()
current=int((cg/'memory.current').read_text())
events=dict(line.split() for line in (cg/'memory.events').read_text().splitlines())
print('memory_cgroup',maximum,current,events,flush=True)
assert int(maximum)==64*1024**2
assert current<=int(maximum)+4*1024**2
assert int(events['max'])>0
codes=[a.wait(),b.wait()]
print('memory_children',codes,flush=True)
# A swap-capable kernel can reclaim pages without killing a child. The shared
# memory.current/max and max-pressure event above verify the aggregate boundary.
'''
            r=run_isolated_tree(['/usr/bin/python3','-c',script],root,
                dict(output=root,quota_root=root,scene_limit=1024**2,text_limit=1024**2,seconds=15),
                container_limits=dict(memory='64m',pids=16))
            log=(root/'process.log').read_text()
            self.assertEqual(r['exit_code'],0,log)
            self.assertIn('pids_started',log);self.assertIn('memory_children',log)
            inspect=subprocess.run(['docker','--host',os.environ['DOCKER_HOST'],'inspect',r['container_name']],capture_output=True)
            self.assertNotEqual(inspect.returncode,0,'container survived cleanup')
