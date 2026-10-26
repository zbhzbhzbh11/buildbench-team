"""Hash and index existing evidence; no model, VM, build or source changes."""
from pathlib import Path
import sys,json,hashlib,zipfile,csv,datetime
OUT=Path(__file__).resolve().parent;BASE=OUT.parents[1];REPO=BASE/'tmp/official-ten-fixed-eval'
sys.path.insert(0,str(REPO))
from tools.evident_eval import vm_freeze as f,case_batch as b,platform_rounds as p
def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
verified={}
def check(ref):
    path=str(ref['path']);path=Path('D:'+path[6:] if path.startswith('/mnt/d/') else path)
    assert path.is_file() and not path.is_symlink(),path
    got=f.sha(path);assert got==ref['sha256'],path
    verified[str(path.resolve())]=dict(path=str(path.resolve()),bytes=path.stat().st_size,sha256=got)
    return path
materials=read(OUT/'adopted-materials.json')
bundle=BASE/'数据集/buildbench-local-development-v1'
csvrows=list(csv.DictReader((bundle/'case-list.csv').read_text(encoding='utf-8-sig').splitlines()))
assert {x['case_id'] for x in csvrows}=={x['case_id'] for x in materials['cases']} and len(csvrows)==10
with zipfile.ZipFile(f.SOURCE_ARCHIVE) as z:
    assert f.sha(f.SOURCE_ARCHIVE)==f.SOURCE_ARCHIVE_SHA256
    manifest=[]
    for row in materials['cases']:
        c=read(row['source']['public_case_metadata']['path'])
        base=c['release']['dataset']+'/cases/'+c['platform']['direction']+'/'+c['case_id']+'/'
        checks=json.loads(z.read(base+c['paths']['source_input_checksums']))
        actual={Path(x['path']).name:(x['bytes'],x['sha256']) for x in row['source']['case_input_files']}
        expected={x['path']:(x['bytes'],x['sha256']) for x in checks['files']}
        assert actual==expected,(c['case_id'],'source_file_set_differs')
        for item in checks['files']:
            data=z.read(base+c['paths']['source_input']+'/'+item['path'])
            assert (len(data),hashlib.sha256(data).hexdigest())==actual[item['path']]
        data=z.read(base+c['paths']['target_failure_log']);assert hashlib.sha256(data).hexdigest()==row['source']['initial_failure_log']['sha256']
        offline=next(x for x in csvrows if x['case_id']==c['case_id'])
        assert offline['package']==row['package']['name'] and offline['target_architecture']==row['target_architecture']
        assert int(offline['local_timeout_seconds'])==row['configuration']['build']['timeout_seconds']
        manifest.append(dict(case=c,source_files=checks['files'],log_sha256=row['source']['initial_failure_log']['sha256']))
b.once(OUT/'fixed-case-manifest.json',dict(schema='official-ten-case-manifest-v1',N=10,cases=manifest))
f._agent_identity();smoke=read(f.SMOKE_RECEIPT)
assert smoke['code_commit']==f.AGENT_SOURCE_COMMIT and smoke['zip_sha256']==f.bridge.PACKAGE_SHA and smoke['status']=='passed'
for ref in smoke['evidence']:check(ref)
core_report=BASE/'测试结果/evident-vm-continuation-20261025/final-report.json'
core=next(x for x in read(core_report)['cases'] if x['name']=='Core')
for key in ['Agent_receipt','build_receipt','official_receipt','official_log']:
    if isinstance(core.get(key),dict):check(core[key])
bookref=read(core_report)['local_book'];book=read(check(bookref));crow=next(x for x in book['cases'][f.bridge.CORE] if x['round']==2)
delivery=crow['delivery'];assert delivery['roundtrip_inventory_sha256']==core['source_tree_sha256'] and delivery['dsc_sha256']==core['selected_DSC_sha256']
check(dict(path=delivery['dsc'],sha256=delivery['dsc_sha256']))
for ref in delivery['source_files']:check(dict(path=str(Path(delivery['dsc']).parent/ref['name']),sha256=ref['sha256']))
receipt=BASE/'测试结果/evident-vm-continuation-20261025/official-resubmission-20261025T145345Z/frozen-official-record/final-official-terminal'/ (f.bridge.CORE+'.json')
official=read(receipt);assert official['case_id']==f.bridge.CORE and official['dsc_sha256']==delivery['dsc_sha256']
for ref in official['evidence']:check(ref)
pilot=BASE/'测试结果/pilot-live-20261025T073614Z'
pilotconfig=read(pilot/'run-config.json');pilotbook=read(pilot/'local-rounds.json')
assert pilotconfig['agent_source_commit']==f.AGENT_SOURCE_COMMIT and pilotconfig['package_sha256']==f.bridge.PACKAGE_SHA
assert [r['round'] for r in pilotbook['cases'][f.bridge.PYBIGWIG]]==[1,2]
assert pilotbook['cases'][f.bridge.PYBIGWIG][-1]['status']=='unchanged'
restored=BASE/'测试结果/runner-posix-return-20261025T105148Z/Ectrans-R1-recovered-acceptance'
restored_result=read(restored/'result.json')
history=dict(schema='official-ten-history-audit-v1',audited_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    historical_reuse=True,new_Agent_runs=0,new_builds=0,new_model_cost_cny=0,
    Core=dict(report=b.ref(core_report),book=bookref,summary=core,selected_row=crow,official_receipt=b.ref(receipt),official_raw_status=official['status'],log_completeness=official.get('log_completeness'),last_actual_date=official['observed_at_utc']),
    Ectrans=dict(original_config=b.ref(pilot/'run-config.json'),original_book=b.ref(pilot/'local-rounds.json'),original_row=pilotbook['cases'][f.bridge.ECTRANS][0],restored_result=b.ref(restored/'result.json'),restored_result_data=restored_result,analysis_reference=b.ref(restored.parent/'reports/ectrans-R1-restored-analysis.json'),feedback_to_Agent='only actual candidate and original trusted full build log; human package analysis excluded'),
    Pybigwig=dict(config=b.ref(pilot/'run-config.json'),book=b.ref(pilot/'local-rounds.json'),rows=pilotbook['cases'][f.bridge.PYBIGWIG],next_action='stopped after R2 original-tree reversal; no R3 without new evidence'),
    HTML=dict(kind='unmodified_pass_historical_route',route=next(x for x in materials['cases'] if x['package']['name']=='html-xml-utils')['historical_route_evidence'],counts_as_repair_success=False),
    Libunwind=dict(kind='environment_blocked',route=next(x for x in materials['cases'] if x['package']['name']=='libunwind')['historical_route_evidence'],counts_as_repair_success=False,action='no source changes for emulator failure; keep other cases moving'),
    new_Cases=[x['case_id'] for x in materials['cases'] if x['package']['name'] in ['rust-subversion','libmceliece','libbpp-qt','python-intbitset','libevtx']],
    verified_evidence=list(verified.values()))
b.once(OUT/'history-audit.json',history)
b.once(OUT/'batch-budget.json',dict(schema='evident-model-batch-budget-v1',id=hashlib.sha256(b'official-ten-fixed-20261026').hexdigest(),limit_cny=10))
print(json.dumps(dict(fixed_N=10,official_source_and_logs_verified=True,Smoke_evidence_files=len(smoke['evidence']),historical_evidence_hashes=len(verified),Core_selected_round=2,Core_candidate=delivery['roundtrip_inventory_sha256'],Core_official_raw_status=official['status'],Pybigwig_rounds=2,Ectrans_R1_preserved=True,new_Agent_calls=0),ensure_ascii=False))
