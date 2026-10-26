"""Official 200-case coverage is a catalog ledger, not an evaluation result."""
from collections import Counter
import io
import pathlib
import zipfile

from .identity import is_sha, timestamp
from .reporting import csv_bytes, json_bytes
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
    return {'schema_version':'buildbench.coverage.v1', 'title':'200例覆盖盘点与待执行台账',
            'experiment_status':'未形成统一200例实验', 'statistics_cutoff':config['statistics_cutoff'],
            'catalog':config['catalog'], 'release':config['release'], 'archive':config['archive'],
            'dataset':catalog['dataset'], 'version':catalog['version'], 'case_count':200,
            'material_counts':dict(sorted(Counter(r['material_status'] for r in rows).items())),
            'direction_counts':dict(sorted(Counter(r['direction'] for r in rows).items())),
            'cases':rows, 'issues':snapshot.issues, 'evidence_index':snapshot.files}


def write_coverage(value, output):
    output = pathlib.Path(output)
    lines = ['# 200例覆盖盘点与待执行台账', '', '**未形成统一200例实验。**', '',
             f"统计截止时间：{value['statistics_cutoff']}。", '',
             f"官方集合：{value['dataset']} {value['version']}，精确唯一ID共200个。",
             f"清单SHA256：`{value['catalog']['sha256']}`；与官方发布ZIP内manifest逐字节核对。", '',
             '材料状态：'+str(value['material_counts'])+'。环境路线状态独立保留未知。',
             '这份台账没有 L/N 或 S/N 成绩；未导入多个小实验的成功分子，没有宣称已完成200例评估。', '',
             '| 精确Case ID | 材料状态 | 环境状态 | 执行状态 |', '| --- | --- | --- | --- |']
    lines.extend(f"| {r['case_id']} | {r['material_status']} | {r['environment_status']} | {r['execution_status']} |" for r in value['cases'])
    lines += ['', '问题与证据见 coverage.json 和 issues.json。材料任务尚未发布可识别的清单时，保留未知。', '']
    for name, raw in {'coverage.json':json_bytes(value), 'coverage.csv':csv_bytes(value['cases'], ['case_id','source_sha256','target_arch','direction','material_status','material_evidence','environment_status','execution_status','current_agent_success','next_action']), 'coverage.md':('\n'.join(lines)+'\n').encode(), 'issues.json':json_bytes(value['issues'])}.items():
        atomic_write(output/name, raw, immutable=True)
    return output
