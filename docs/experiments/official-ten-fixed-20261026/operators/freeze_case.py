"""Create one frozen execution subset of the fixed ten. No Agent/model POST."""
from pathlib import Path
import copy,datetime,json,subprocess,sys,uuid
OUT=Path(__file__).resolve().parent;BASE=OUT.parents[1];REPO=BASE/'tmp/official-ten-fixed-eval'
sys.path.insert(0,str(REPO))
from tools.evident_eval import case_catalog as c,case_batch as b,case_acceptance_vm as prep
from tools.evident_eval import vm_freeze as f,vm_authority as auth,vm_credential,vm_account,vm_experiment,vm_bridge as bridge
from tools.evident_eval import platform_rounds as platform,vm_resources
from tools.evident_eval.source import sha
from tools.evident_eval.vm_link import VMLink
def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def git(*args):return subprocess.check_output(['git','-C',str(REPO),*args],encoding='utf-8').strip()
name=sys.argv[1];alias={'libbpp-qt':'qt','rust-subversion':'rust','python-intbitset':'intbitset','libevtx':'evtx','libmceliece':'mceliece','ectrans':'ectrans'}[name]
early=datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(hours=8)
if early.weekday()<5 and (9<=early.hour<12 or 14<=early.hour<18):
    boundary=early.replace(hour=12 if early.hour<12 else 18,minute=0,second=0,microsecond=0)
    assert (boundary-early).total_seconds()>1250,'current_peak_window_too_short; wait for next tariff period before creating run'
directory=BASE/'测试结果/t10-20261026'/alias
assert not directory.exists(),'existing_case_run_preserved; inspect and resume instead of recreating'
assert not git('status','--porcelain=v1'),'committed_clean_Runner_required'
commit=git('rev-parse','HEAD');materials=read(OUT/'adopted-materials.json')
material=next(x for x in materials['cases'] if x['package']['name']==name);cid=material['case_id']
probe=read(OUT/'vm-probe.json');guest=next(x for x in probe['cases'] if x['case_id']==cid)
conf=material['configuration'];build=conf['build'];source=material['source']
assert read(conf['manifest']['path'])==guest['manifest'],'adopted_manifest_differs_from_VM'
expected={str(Path(ref['path']).relative_to(material['case_directory'])).replace('\\','/'):(ref['bytes'],ref['sha256'])
    for ref in [conf['manifest'],conf['buildconfig'],conf['dependency_lock'],*conf['dependency_files'],*source['case_input_files']]}
actual={x['path']:(x['bytes'],x['sha256']) for x in guest['inventory']}
assert all(actual.get(k)==v for k,v in expected.items()),'selected_materials_differ_from_VM'
directory.parent.mkdir(parents=True,exist_ok=True)
# Reuse a completed source-only native proof, never an unfinished producer file.
proof_folder=None
if name!='ectrans':
    roots=[BASE/'测试结果/runner-pilot-20261026/native',OUT/'native']
    paths=[path for root in roots if root.exists() for path in root.rglob('source-proof.json')]
    for path in paths:
        folder=path.parent
        if read(path)['case_id']==cid:
            receipt=read(folder/'receipt.json')
            if receipt['status']=='passed' and receipt['returncode']==0:proof_folder=folder;break
    assert proof_folder is not None,'native_source_preparation_needed_for_case'
    proof=prep.verified_preparation(proof_folder,cid);inventory=proof['source_inventory']
    source_proof_ref=b.ref(proof_folder/'source-proof.json')
else:
    old=read(BASE/'测试结果/evident-seven-pilot-20261025T065507Z/receipts/source-tree-proof.json')
    original=next(x for x in old['cases'] if x['case_id']==cid);inventory=original['source_inventory']
    source_proof_ref=b.ref(BASE/'测试结果/evident-seven-pilot-20261025T065507Z/receipts/source-tree-proof.json')
tree=platform.digest(inventory)
directory.mkdir()
normalized=dict(schema='buildbench-dependency-lock-v1',case_id=cid,architecture=build['architecture'],
    official_lock=conf['dependency_lock'],files=[{k:x[k] for k in ('path','bytes','sha256')} for x in conf['dependency_files']])
b.once(directory/'dependencies.json',normalized)
native=build['architecture']=='x86_64';emulator=copy.deepcopy(probe['emulator'])
cpu=dict(mode='native',model=None,tool_emulator=emulator) if native else dict(mode='qemu',model='max',
    qemu_sha256=emulator['qemu_sha256'],handler_path=emulator['handler_path'],handler_sha256=emulator['handler_sha256'],interpreter_path=emulator['interpreter_path'])
script=Path(probe['native_script'] if native else probe['root']+'/run.sh')
host_script=(BASE/'environment/official-validator-vm-20261023/source-build-validation-20261023T153915Z/followup-20261024T013159Z/scripts'/script.name if native else BASE/'数据集/buildbench-local-development-v1/run.sh')
script_ref=b.ref(host_script);assert script_ref['sha256']==(probe['native_script_sha256'] if native else bridge.OFFICIAL_SCRIPT_SHA)
expected_artifacts=guest['manifest']['expected_artifacts'];timeout=build['timeout_seconds']
route=dict(kind='catalog-case',root=probe['root'],case_relative='cases/'+cid,script=script.as_posix(),script_sha256=script_ref['sha256'],
    image_id=material['image']['oci_index_digest'],image_platform=material['image']['platform'],image_tag=material['image']['published_tag'],
    jobs=build['jobs'],inner_timeout_seconds=timeout,official_timeout_seconds=timeout,outer_timeout_seconds=timeout+600,
    global_lock=bridge.GLOBAL_LOCK,frozen_files=probe['frozen_files'],case_inventory=guest['inventory'],target_architecture=build['architecture'],
    cpu=copy.deepcopy(cpu),parameters=[],expected_artifacts=expected_artifacts,source_return_mode='posix_archive_v1')
if native:route['native_proof']=copy.deepcopy(probe['native_proof'])
else:route['qemu_binary']=emulator['binary']
top={x.split('/')[0] for x in inventory};allowed=sorted(x+'/' if any(k.startswith(x+'/') for k in inventory) else x for x in top)
row=dict(case_id=cid,source=b.ref(f.SOURCE_ARCHIVE),manifest={k:conf['manifest'][k] for k in ('path','bytes','sha256')},
    dependencies=b.ref(directory/'dependencies.json'),original_tree_sha256=tree,allowed_paths=allowed,
    materials=[{k:conf['buildconfig'][k] for k in ('path','bytes','sha256')},{k:conf['dependency_lock'][k] for k in ('path','bytes','sha256')},source_proof_ref,
        {k:material['image']['archive'][k] for k in ('path','bytes','sha256')},b.ref(OUT/'adopted-materials.json')],
    material_variant=material['selected_material_variant'],material_release=material['material_release'],
    route_label='local_native_x86_composite' if native else 'official_ARM64_wrapper_on_QEMU',
    build=dict(type='vm-script-case-v1',script=script_ref,image_id=route['image_id'],image_platform=route['image_platform'],
        architecture=build['architecture'],cpu=cpu,jobs=build['jobs'],timeout_seconds=timeout,outer_timeout_seconds=timeout+600,
        parameters=[],expected_artifacts=expected_artifacts,vm_route=route))
catalog=dict(schema=c.SCHEMA,catalog_id='official-ten-fixed-20261026-'+alias,cases=[row])
policy=dict(schema=c.POLICY,allowed_roots=[str(BASE)],case_bindings={cid:c.digest(row)},
    review_basis='Explicit fixed-ten authorization; exact final materials, actual native inventory, immutable official wrapper and deps; source tree only')
b.once(directory/'catalog.json',catalog);b.once(directory/'policy.json',policy)
manager=b.Batch.create(directory/'batch',catalog,policy)
selected=next(x for x in read(OUT/'fixed-case-manifest.json')['cases'] if x['case']['case_id']==cid)
b.once(directory/'cases.json',dict(cases=[selected]))
b.once(directory/'source-proof.json',dict(schema='buildbench-original-source-proof-v1',Agent_started=False,model_calls=0,Case_builds=0,
    cases=[dict(case_id=cid,original_tree_hash=tree,source_inventory=inventory,source_only_extracted=True,original_package_built=False)],
    native_proof=source_proof_ref))
now=datetime.datetime.now(datetime.timezone.utc);china=now+datetime.timedelta(hours=8)
peak=china.weekday()<5 and (9<=china.hour<12 or 14<=china.hour<18)
end=china.replace(hour=(12 if china.hour<12 else 18),minute=0,second=0,microsecond=0) if peak else china.replace(hour=(9 if china.hour<9 else 14 if china.hour<14 else 9),minute=0,second=0,microsecond=0)
if end<=china:end+=datetime.timedelta(days=1)
end-=datetime.timedelta(hours=8)
assert (end-now).total_seconds()>1210,'tariff_window_too_short; wait for next tariff period; no paid start'
rates=dict(currency='CNY',uncached_input_cny_per_m=2 if peak else 1,cached_input_cny_per_m=.04 if peak else .02,
    output_cny_per_m=8 if peak else 4,source='https://api-docs.deepseek.com/zh-cn/quick_start/pricing/',valid_until=end.isoformat())
pricing=dict(pricing=rates,valid_from_utc=now.isoformat(),valid_until_utc=end.isoformat())
credential=vm_credential.load_configured()
observation=vm_account.observe_account(credential.profile,credential.secret,directory/'account-freeze',
    account_identity_sha256=credential.metadata['account_identity_sha256'],ledger_path=auth.CANONICAL_LEDGER)
remote=f.bridge.REMOTE+'/sessions/ten-'+alias+'-'+now.strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8]
resume_manifest=OUT/'ectrans-history/resume-manifest-v3.json' if name=='ectrans' else None
result=f.create_run(directory/'vm',case_manifest=directory/'cases.json',source_archive=f.SOURCE_ARCHIVE,source_tree_proof=directory/'source-proof.json',
    credential_metadata=credential.metadata,account_observation=observation,remote_root=remote,catalog_batch=manager.run_dir,
    selected_case_ids=[cid],pricing_window=pricing,catalog_batch_budget=read(OUT/'batch-budget.json'),resume_manifest=resume_manifest)
credential.secret=b'';config=read(directory/'vm/run-config.json')
if resume_manifest:
    manifest=read(resume_manifest);rows=manifest['inherited_rows'][0]['rows']
    b.once(directory/'vm/local-rounds.json',dict(schema='evident-local-rounds-v1',feedback_source='local_development',package_sha256=bridge.PACKAGE_SHA,
        cases={cid:[dict(x,imported_agent_from=config['vm_resume']) for x in rows]}))
vm_resources.host_check()
with auth.host_lock(bridge.HOST_SERIAL.with_suffix('.lock')):
    assert auth.HostSerialGuard()._state()['active'] is None,'other_task_active; frozen_run_preserved_unstaged'
    with VMLink(config['vm_runner'],remote) as link:
        link.prepare()
        for item in config['vm_runner_inventory']:link.put(REPO/item['path'],'staged/runner/'+item['path'],item['sha256'])
        stage=dict(remote_root=remote,runner_root=remote+'/staged/runner',runner_files=config['vm_runner_inventory'])
        for key,label in [('agent_package','agent.zip'),('source_archive','original-cases.zip'),('case_manifest','cases.json')]:
            path=Path(config[key]);h=sha(path);stage[key]=dict(path=link.put(path,'staged/data/'+label,h),sha256=h)
        stage['config_path']=link.put(directory/'vm/run-config.json','staged/data/run-config.json',sha(directory/'vm/run-config.json'))
        stage['config_sha256']=sha(directory/'vm/run-config.json');b.once(directory/'vm/vm-staging.json',stage)
vm_experiment.Experiment(directory/'vm')
b.once(directory/'location.json',dict(fixed_universe=b.ref(OUT/'fixed-case-manifest.json'),fixed_N=10,case_id=cid,run=str(directory/'vm'),batch=str(manager.run_dir),Runner_git=commit,freeze=result))
print(json.dumps(dict(frozen=True,case_id=cid,run=str(directory/'vm'),batch=str(manager.run_dir),Runner_git=commit,tariff='peak' if peak else 'offpeak',rates=rates,Agent_started=False,model_POSTs=0)))
