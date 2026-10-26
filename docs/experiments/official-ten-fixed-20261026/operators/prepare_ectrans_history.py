"""Derive a new read-only history view of the completed, recovered R1."""
import copy,json,sys,shutil,tarfile
from pathlib import Path
OUT=Path(__file__).resolve().parent;BASE=OUT.parents[1];REPO=BASE/'tmp/official-ten-fixed-eval'
sys.path.insert(0,str(REPO))
from tools.evident_eval import case_batch as b,vm_catalog_resume as resume,vm_link,platform_rounds as p,vm_bridge as bridge
from tools.evident_eval.source import save,sha
def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
OLD=BASE/'测试结果/pilot-live-20261025T073614Z'
REC=BASE/'测试结果/runner-posix-return-20261025T105148Z'
native=REC/'receipts/ectrans-native-audit';accepted=REC/'Ectrans-R1-recovered-acceptance'
original=read(OLD/'local-rounds.json')['cases'][bridge.ECTRANS][0]
returned=read(REC/'receipts/ectrans-archive-return/archive-import.json')
raw=read(returned['receipt']['path']);proof=read(native/'audit-proof.json');result=read(accepted/'result.json')
ws=OUT/'ectrans-history/workspace';assert not ws.exists(),'preserve_existing_history_view'
ws.mkdir(parents=True)
with tarfile.open(returned['archive']['path'],'r:') as z:
    for name in ['input/case.json','input/initial-build.log','input/external-history.json','output/trajectory.json','agent-process-receipt.json']:
        dest=ws/name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(z.extractfile('workspace/'+name).read())
dest=ws/'output/agent-delivery';shutil.copytree(native/'delivered-source',dest)
row=copy.deepcopy(original)
delivery=copy.deepcopy(raw['delivery']);delivery['dsc']=str(dest/Path(delivery['dsc']).name)
row.update(workspace=str(ws),status='delivered',delivery=delivery,quality=proof['quality'],replay=proof['replay'],
    posix_archive=dict(schema='buildbench-restored-history-v1'),historical_reuse=True,
    historical_Runner_git=read(accepted/'freeze.json')['runner_git'],reason='recovered_original_R1_source_failure_no_Agent_replay')
feedback=copy.deepcopy(result['feedback']);oldout=Path(feedback['log_path']).parent
newout=ws/'independent-final-workspace/output'/oldout.name
shutil.copytree(oldout,newout)
for k in ('feedback.json',):
    path=newout/k;value=read(path);value=vm_link.rebase(value,str(accepted/'validation'),str(ws/'independent-final-workspace'))
    value=vm_link.rebase(value,str(accepted/'agent-process-receipt.json'),str(ws/'agent-process-receipt.json'))
    save(path,value)
feedback=read(newout/'feedback.json')
save(ws/'independent-final-workspace/output/vm-intent.json',read(newout/'request.json'))
quality=dict(schema='evident-local-quality-v1',feedback_source='local_development',case_id=bridge.ECTRANS,round=1,
    original_hash=row['original_hash'],candidate_hash=delivery['roundtrip_inventory_sha256'],dsc_sha256=delivery['dsc_sha256'],review=row['quality'])
save(ws/'output/local-quality.json',quality)
validation=dict(feedback,schema='evident-local-feedback-v1',feedback_source='local_development',validation_scope='controlled_local',
    case_id=bridge.ECTRANS,round=1,dsc_sha256=delivery['dsc_sha256'],log_sha256=sha(feedback['log_path']),
    build_evidence=b.ref(newout/'feedback.json'),launch_evidence=b.ref(newout/'launch.json'),
    quality_evidence=b.ref(ws/'output/local-quality.json'),quality=row['quality'],
    independent_final_acceptance_seconds=result['acceptance_seconds'])
row['validation']=validation;row['quality_evidence']=b.ref(ws/'output/local-quality.json')
save(ws/'output/local-build-feedback.json',validation);save(ws/'output/case-result.json',original['result'])
save(ws/'output/local-build-intent.json',dict(feedback_source='local_development',case_id=bridge.ECTRANS,round=1,
    dsc_sha256=delivery['dsc_sha256'],candidate_hash=delivery['roundtrip_inventory_sha256'],agent_exit_evidence=b.ref(ws/'agent-process-receipt.json')))
wrapper=dict(schema='buildbench-restored-history-row-v1',row=row,origin=b.ref(REC/'inputs/saved-R1-origin.json'),
    returned=b.ref(REC/'receipts/ectrans-archive-return/archive-import.json'),proof=b.ref(native/'audit-proof.json'),
    index=b.ref(native/'source-tree-index.json'),tree=b.ref(native/'source-trees.tar'),flat_directory=str(native/'delivered-source'),
    result=b.ref(accepted/'result.json'),derived_files=[b.ref(x) for x in sorted(ws.rglob('*')) if x.is_file()])
b.once(OUT/'ectrans-history/restored-row.json',wrapper)
restored={bridge.ECTRANS:b.ref(OUT/'ectrans-history/restored-row.json')}
manifest=resume.build_manifest(OLD,[bridge.ECTRANS],restored)
b.once(OUT/'ectrans-history/resume-manifest.json',manifest)
# The exact production feedback packer must consume it, including raw file
# inventories, before this view can become an input to a paid R2.
bundle=pkg=__import__('tools.evident_eval.vm_experiment',fromlist=['guest_feedback_bundle']).guest_feedback_bundle(row,OUT/'ectrans-history/free-feedback-stage')
b.once(OUT/'ectrans-history/free-feedback-bundle.json',bundle)
print(json.dumps(dict(derived_history=True,actual_rounds_consumed=1,next_round=2,
    candidate=delivery['roundtrip_inventory_sha256'],feedback_log_sha256=validation['log_sha256'],
    feedback_files=len(bundle['files']),Agent_replayed=False,human_package_analysis_included=False)))
