"""Resume only public-file staging for an already frozen, unstarted case."""
from pathlib import Path
import sys,json,subprocess
OUT=Path(__file__).resolve().parent;BASE=OUT.parents[1];REPO=BASE/'tmp/official-ten-fixed-eval'
sys.path.insert(0,str(REPO))
from tools.evident_eval import case_batch as b,vm_authority as auth,vm_bridge as bridge,vm_experiment,vm_resources
from tools.evident_eval.vm_link import VMLink
from tools.evident_eval.source import sha
alias=sys.argv[1];assert alias in ('qt','rust','intbitset','evtx','mceliece','ectrans')
directory=BASE/'测试结果/t10-20261026'/alias;run=directory/'vm';config=json.loads((run/'run-config.json').read_text(encoding='utf-8'))
assert subprocess.check_output(['git','-C',str(REPO),'rev-parse','HEAD'],text=True).strip()==config['code_commit']
assert not subprocess.check_output(['git','-C',str(REPO),'status','--porcelain=v1'],text=True).strip()
remote=config['vm_session_root'];vm_resources.host_check()
with auth.host_lock(bridge.HOST_SERIAL.with_suffix('.lock')):
    assert auth.HostSerialGuard()._state()['active'] is None,'other_task_active; keep frozen staging pending'
    with VMLink(config['vm_runner'],remote) as link:
        link.prepare()
        for item in config['vm_runner_inventory']:link.put(REPO/item['path'],'staged/runner/'+item['path'],item['sha256'])
        stage=dict(remote_root=remote,runner_root=remote+'/staged/runner',runner_files=config['vm_runner_inventory'])
        for key,label in [('agent_package','agent.zip'),('source_archive','original-cases.zip'),('case_manifest','cases.json')]:
            path=Path(config[key]);h=sha(path);stage[key]=dict(path=link.put(path,'staged/data/'+label,h),sha256=h)
        stage['config_path']=link.put(run/'run-config.json','staged/data/run-config.json',sha(run/'run-config.json'))
        stage['config_sha256']=sha(run/'run-config.json');b.once(run/'vm-staging.json',stage)
vm_experiment.Experiment(run)
b.once(directory/'location.json',dict(fixed_universe=b.ref(OUT/'fixed-case-manifest.json'),fixed_N=10,case_id=config['case_ids'][0],
    run=str(run),batch=str(directory/'batch'),Runner_git=config['code_commit'],stage_complete=True))
print(json.dumps(dict(staged=True,run=str(run),Agent_started=False,model_POSTs=0)))
