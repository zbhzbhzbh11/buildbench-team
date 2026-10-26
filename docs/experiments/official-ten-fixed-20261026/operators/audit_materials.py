"""Read immutable releases and verify only the authorized ten material sets."""
from pathlib import Path
import datetime
import hashlib
import json

BASE=Path('D:/竞赛/build-bench')
OUT=Path(__file__).resolve().parent
REL=BASE/'环境材料盘点/200cases-config-20261026T100644'
NAMES=['libbpp-core','rust-subversion','ectrans','libmceliece','libbpp-qt','python-intbitset','pybigwig','libevtx','html-xml-utils','libunwind']
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def sha(p):
    with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def save(p,j):
    with Path(p).open('x',encoding='utf-8') as f:json.dump(j,f,ensure_ascii=False,indent=2)
seen={}
def verify(ref):
    p=Path(ref['path']);key=str(p.resolve())
    if key not in seen:
        actual=sha(p);assert actual==ref['sha256'],('hash_mismatch',key)
        if 'bytes' in ref:assert p.stat().st_size==ref['bytes'],('size_mismatch',key)
        seen[key]=dict(path=key,bytes=p.stat().st_size,sha256=actual)
    else:assert seen[key]['sha256']==ref['sha256']
    return seen[key]

handoff=read(REL/'handoff.final.json');assert handoff['publication_state']=='final'
for key in ['preferred_small_batch','small_batch_handoff','full_200_catalog','verification']:
    verify(handoff[key])
small=read(handoff['preferred_small_batch']['path']);full=read(handoff['full_200_catalog']['path'])
assert small['publication_state']==full['publication_state']=='final'
smallmap={c['case_id']:c for c in small['cases']}
rows=[]
for name in NAMES:
    original=next(c for c in full['cases'] if c['package']['name']==name)
    verify(original['case_record_file']);verify(original['selected_variant_execution_profile'])
    profile=read(original['selected_variant_execution_profile']['path'])
    assert profile['case_id']==original['case_id'] and profile['variant_id']==original['selected_material_variant']
    src=original['source'];c=smallmap.get(original['case_id'])
    files=(c['source']['case_input_files'] if c else [dict(path=str(Path(profile['case_directory'])/'input'/f['filename']),bytes=f['bytes'],sha256=f['sha256']) for f in src['files']])
    if c:
        conf=c['configuration'];image=c['image'];source=c['source']
    else:
        lock=read(profile['dependency_lock']['path'])
        dependencies=[]
        for d in lock['dependencies']:
            candidates=[Path(profile['case_directory'])/folder/d['filename'] for folder in profile['build']['dependency_dirs']]
            found=[p for p in candidates if p.is_file()]
            assert len(found)==1,('dependency_path_not_unique',d['filename'])
            dependencies.append(dict(path=str(found[0]),bytes=d.get('bytes',found[0].stat().st_size),sha256=d['sha256']))
        conf={k:profile[k] for k in ['manifest','buildconfig','dependency_lock','build']}
        conf['dependency_files']=dependencies
        image=dict(archive=profile['image_archive'],oci_index_digest=profile['image_oci_index_digest'],platform=profile['image_platform'],published_tag='buildbench-validator-runtime:local-development-v1')
        source=dict(original_source_archive=src['original_source_archive'],case_input_files=files,initial_failure_log=src['initial_failure_log'],public_case_metadata=src['public_case_metadata'])
    for ref in [source['original_source_archive'],*files,source['initial_failure_log'],source['public_case_metadata'],conf['manifest'],conf['buildconfig'],conf['dependency_lock'],*conf['dependency_files'],image['archive']]:verify(ref)
    public=read(source['public_case_metadata']['path'])
    assert public['case_id']==original['case_id']
    manifest=read(conf['manifest']['path'])
    assert manifest['case_id']==original['case_id']
    rows.append(dict(case_id=original['case_id'],package=original['package'],target_architecture=original['target_architecture'],selected_material_variant=original['selected_material_variant'],source=source,configuration=conf,image=image,case_directory=c['case_directory'] if c else original['case_directory'],profile=profile,historical_route_evidence=original['historical_route_evidence'],preserved_existing_result=original['preserved_existing_result'],material_release='batch-v3' if c else 'coverage-v1'))
    print(json.dumps(dict(case_id=original['case_id'],version=original['package']['version'],architecture=original['target_architecture'],dependencies=len(conf['dependency_files'])),ensure_ascii=False),flush=True)
save(OUT/'adopted-materials.json',dict(schema='official-ten-adopted-materials-v1',publication_state='final',created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),N=10,release_handoff=dict(path=str(REL/'handoff.final.json'),sha256=sha(REL/'handoff.final.json')),release_refs={k:handoff[k] for k in ['preferred_small_batch','full_200_catalog']},cases=rows,verified_files=list(seen.values())))
print('verified_files',len(seen))
