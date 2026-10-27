"""Read-only explicit adapter for published small material batch v1/1.0.0."""
from pathlib import Path

from . import case_catalog as c,coverage_handoff as h,material_catalog_import as mi


def load_batch(adopted,workspace):
    root=c.plain(Path(workspace).absolute());entry=adopted['payload']
    chosen=entry['preferred_runner_release'];release=chosen['release_id'];reference=chosen['artifact']
    matches=[r for r in entry['published_final_versions'] if r.get('release_id')==release
        and r.get('status')=='final' and r.get('artifact')==reference]
    c.need(len(matches)==1,'material_release_not_published_final')
    path=c.check_ref(reference,[str(root)]);value=c.read(path)
    c.need(value.get('schema')=='buildbench.runner-material-batch.v1' and value.get('schema_version')=='1.0.0'
        and value.get('publication_state')=='final' and value.get('release_id')==release,'unknown_or_unpublished_material_batch')
    rows=value.get('cases',[]);ids=[row['case_id'] for row in rows]
    c.need(3<=len(ids)<=5 and len(set(ids))==len(ids) and ids==value.get('case_ids')
        and len(ids)==value.get('case_count'),'small_material_fixed_set_invalid')
    cache={}
    for row in rows:
        c.need(row.get('schema')=='buildbench.runner-material-case.v1' and row.get('schema_version')=='1.0.0'
            and row.get('selected_material_variant')=='official-offline-development-v1','unsupported_small_material_variant')
        for item in h.references(row):
            actual={**item,'bytes':item.get('bytes',c.plain(item['path']).stat().st_size)}
            c.check_ref(actual,[str(root)],cache)
        manifest=c.read(row['configuration']['manifest']['path'])
        c.need(manifest.get('case_id')==row['case_id'] and manifest.get('build')==row['configuration']['build']
            and manifest['build']['architecture']==row['target_architecture']
            and manifest.get('expected_artifacts')==row['expected_artifacts']['patterns'],
            'small_material_manifest_contract_mismatch')
        metadata=c.read(row['source']['public_case_metadata']['path'])
        c.need(metadata.get('case_id')==row['case_id'] and metadata.get('platform',{}).get('target_arch')==row['target_architecture'],
            'small_material_public_identity_mismatch')
        source=row['source'];files=source['case_input_files']
        adapted=dict(source=dict(original_source_archive=source['original_source_archive'],files=[
            dict(tar_member='input/'+Path(item['path']).name,bytes=item['bytes'],sha256=item['sha256'],official_sha256=item['sha256'])
            for item in files]))
        mi._source(adapted,[str(root)],cache)
    return dict(schema='buildbench-small-material-admission-v1',adopted_entry_version=adopted['version'],
        adopted_release=release,artifact=reference,cases=rows,files_hashed=len(cache),execution_started=False,
        execution_authority_from_materials=False)
