"""Official 200-case coverage is a catalog ledger, not an evaluation result."""
from collections import Counter
import io
import pathlib
import zipfile

from .identity import is_sha, timestamp
from .reporting import csv_bytes, json_bytes, counts_text
from .snapshot import atomic_write


def build_coverage(config, snapshot):
    if not isinstance(config, dict) or config.get('schema_version') != 'buildbench.coverage-config.v1':
        raise ValueError('unknown_coverage_schema')
    timestamp(config.get('statistics_cutoff'))
    catalog = snapshot.json(config.get('catalog'))
    release = snapshot.json(config.get('release'))
    archive = snapshot.read(config.get('archive'))
    if not isinstance(catalog, dict) or catalog.get('schema_version') != 'buildbench.development-manifest.v0.1' or catalog.get('case_count') != 200 or not isinstance(catalog.get('cases'), list):
        raise ValueError('official_catalog_invalid_or_unavailable')
    if not isinstance(release, dict) or release.get('schema_version') != 'buildbench.release.v0.1' or release.get('dataset') != catalog.get('dataset') or release.get('version') != catalog.get('version') or release.get('case_count') != 200:
        raise ValueError('official_release_identity_mismatch')
    if not archive or not any(f.get('sha256') == config['archive'].get('sha256') and f.get('path') == pathlib.Path(config['archive']['path']).name for f in release.get('files', []) if isinstance(f,dict)):
        raise ValueError('official_archive_identity_mismatch')
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            name = catalog['dataset']+'/manifest.json'
            if z.namelist().count(name) != 1 or z.read(name) != snapshot.read(config['catalog']):
                raise ValueError('official_catalog_archive_member_mismatch')
    except zipfile.BadZipFile:
        raise ValueError('official_archive_invalid') from None
    cases = catalog['cases']
    ids = [c.get('case_id') for c in cases if isinstance(c,dict)]
    if len(cases) != 200 or len(ids) != 200 or len(set(ids)) != 200 or any(not isinstance(cid,str) or not cid for cid in ids):
        raise ValueError('official_catalog_case_count_or_duplicate_id')
    originals = {c['case_id']:c.get('integrity', {}).get('source_input_aggregate_sha256') for c in cases}
    if not all(is_sha(x) for x in originals.values()):
        raise ValueError('official_catalog_source_identity_missing')
    material_rows = {}
    final_rows={};runner={}
    if config.get('material_entry'):
        from .final_materials import read_published_materials
        final_rows=read_published_materials(config['material_entry'],config['catalog']['sha256'],originals,snapshot)
    elif config.get('material_handoff'):
        from .final_materials import read_final_materials
        final_rows=read_final_materials(config['material_handoff'],config['catalog']['sha256'],originals,snapshot)
    if config.get('runner_publication'):
        from .runner_exports import read_runner_publication
        material_sha=next(iter(final_rows.values()))['material_catalog_sha256'] if final_rows else None
        runner=read_runner_publication(config['runner_publication'],material_sha,snapshot)
    conflicts = set()
    for ref in config.get('materials', []):
        value = snapshot.json(ref)
        if not isinstance(value, dict) or value.get('schema_version') != 'buildbench.materials.v1' or value.get('catalog_sha256') != config['catalog']['sha256'] or not isinstance(value.get('cases'), list):
            snapshot.issue('unknown_or_unmatched_materials_schema', ref.get('path'))
            continue
        for row in value['cases']:
            if not isinstance(row, dict):
                snapshot.issue('invalid_material_row', ref.get('path'))
                continue
            cid = row.get('case_id')
            if cid not in originals or row.get('source_sha256') != originals[cid] or row.get('status') not in {'complete','partial','missing','unknown'} or not snapshot.verify(row.get('evidence')):
                snapshot.issue('material_case_identity_or_evidence_pending', ref.get('path'), case_id=cid)
                continue
            if cid in material_rows and material_rows[cid] != row:
                conflicts.add(cid)
                snapshot.issue('material_status_conflict', ref.get('path'), case_id=cid)
            material_rows[cid] = row
    rows = []
    for case in sorted(cases, key=lambda c:c['case_id']):
        cid = case['case_id']
        material = material_rows.get(cid, {}) if cid not in conflicts else {}
        rows.append({'case_id':cid, 'source_sha256':originals[cid], 'target_arch':case.get('platform', {}).get('target_arch'),
                     'direction':case.get('platform', {}).get('direction'),
                     'material_status':material.get('status','unknown'), 'material_evidence':material.get('evidence',[]),
                     'environment_status':'unknown', 'execution_status':'待建立统一冻结实验',
                     'current_agent_success':None, 'next_action':'等待材料清单/环境资格及统一实验冻结；本工具不执行任务'})
        if cid in final_rows:rows[-1].update(final_rows[cid])
        if cid in runner.get('cases',{}):rows[-1].update(runner['cases'][cid])
        elif config.get('runner_final_pending'):
            # Material producers' "not run this round" does not describe an
            # independently working Runner whose results are not yet final.
            rows[-1].update(route_integration_status='pending_final_runner_evidence',real_build_validation_status='pending_final_runner_evidence')
    return {'schema_version':'buildbench.coverage.v1', 'title':'200例覆盖盘点与待执行台账',
            'experiment_status':'未形成统一200例实验', 'statistics_cutoff':config['statistics_cutoff'],
            'catalog':config['catalog'], 'release':config['release'], 'archive':config['archive'],
            'dataset':catalog['dataset'], 'version':catalog['version'], 'case_count':200,
            'material_counts':dict(sorted(Counter(r['material_status'] for r in rows).items())),
            'source_identity_counts':dict(Counter(r.get('source_identity_status','unknown') for r in rows)),
            'configuration_counts':dict(Counter(r.get('configuration_status','unknown') for r in rows)),
            'online_exact_materials_complete_cases':sum(r.get('online_exact_materials_complete') is True for r in rows),
            'dependency_inventory_complete_cases':sum(r.get('dependency_count') is not None and r.get('dependencies_missing')==0 for r in rows),
            'route_integration_counts':dict(Counter(r.get('route_integration_status','unknown') for r in rows)),
            'real_build_validation_counts':dict(Counter(r.get('real_build_validation_status','unknown') for r in rows)),
            'runner_publication':runner,'material_handoff':config.get('material_handoff'),'material_entry':config.get('material_entry'),
            'direction_counts':dict(sorted(Counter(r['direction'] for r in rows).items())),
            'cases':rows, 'issues':snapshot.issues, 'evidence_index':snapshot.files}


def write_coverage(value, output):
    output = pathlib.Path(output)
    lines = ['# 200例覆盖盘点与待执行台账', '', '**未形成统一200例实验。**', '',
             f"统计截止时间：{value['statistics_cutoff']}。", '',
             f"官方集合：{value['dataset']} {value['version']}，精确唯一ID共200个。",
             f"清单SHA256：`{value['catalog']['sha256']}`；与官方发布ZIP内manifest逐字节核对。", '',
             '材料状态：'+counts_text(value['material_counts'])+'。',
             '配置引用核验：'+counts_text(value.get('configuration_counts',{}))+'；依赖库存齐全Case：'+str(value.get('dependency_inventory_complete_cases',0))+'。',
             '路线接入：'+counts_text(value.get('route_integration_counts',{}))+'；新Runner真实构建：'+counts_text(value.get('real_build_validation_counts',{}))+'。',
             '材料、配置引用、执行准入和真实构建分别记录。依赖齐全不代表配置、政策、原生落盘或环境资格已满足。',
             '这份台账没有 L/N 或 S/N 成绩；未导入多个小实验的成功分子，没有宣称已完成200例评估。', '',
             '| 精确Case ID | 材料状态 | 依赖present/total | 配置状态 | 路线接入 | 真实构建 | 阻塞原因 |', '| --- | --- | --- | --- | --- | --- | --- |']
    lines.extend(f"| {r['case_id']} | {r['material_status']} | {r.get('dependencies_present','?')}/{r.get('dependency_count','?')} | {r.get('configuration_status','unknown')} | {r.get('route_integration_status','unknown')} | {r.get('real_build_validation_status','unknown')} | {'; '.join(r.get('runner_material_reasons',r.get('blocking_reasons',[])))} |" for r in value['cases'])
    lines += ['', '问题与证据见 coverage.json 和 issues.json。材料任务尚未发布可识别的清单时，保留未知。', '']
    fields=['case_id','source_sha256','target_arch','direction','material_status','material_variant','material_scope','source_identity_status','configuration_status','online_manifest_present','online_buildconfig_present','online_dependency_lock_present','dependency_count','dependencies_present','dependencies_missing','online_exact_materials_complete','available_material_variants','complete_material_variants','route_integration_status','real_build_validation_status','material_gaps','runner_material_reasons','known_differences','material_evidence','environment_status','execution_status','current_agent_success','next_action']
    for name, raw in {'coverage.json':json_bytes(value), 'coverage.csv':csv_bytes(value['cases'], fields), 'coverage.md':('\n'.join(lines)+'\n').encode(), 'issues.json':json_bytes(value['issues'])}.items():
        atomic_write(output/name, raw, immutable=True)
    return output
