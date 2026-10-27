"""One reproducible offline command for published coverage and separate experiments."""
import hashlib
import json
import pathlib

from .adapters import _pending_input
from .capture import capture_runner,ref
from .coverage import build_coverage,write_coverage
from .identity import digest,timestamp
from .handoffs import adopt_shared_inputs
from .pipeline import import_experiment,load_snapshot,store_writer,tool_fingerprint
from .reporting import json_bytes,write_summary,counts_text
from .runner_exports import inspect_runner_export
from .scoring import summarize
from .snapshot import Snapshot,atomic_write,strict_json


def generate_published_overview(config_path,store,output):
    """Freeze entry bytes for this invocation; a later invocation may adopt a new release."""
    config_path=pathlib.Path(config_path).resolve();output=pathlib.Path(output).resolve()
    with store_writer(pathlib.Path(store)/'handoff-captures') as root:
        s=Snapshot(root,base=config_path.parent,forbidden_input_paths=[output/'latest.json'])
        config=s.json({'path':str(config_path)})
        if not isinstance(config,dict) or config.get('schema_version')!='buildbench.overview-config.v1':raise ValueError('unknown_overview_config')
        shared=config.get('shared_handoffs')
        if not isinstance(shared,dict):raise ValueError('shared_handoffs_required')
        cutoff=config['statistics_cutoff'];timestamp(cutoff)
        for role in ['materials','runner']:
            original=shared.get(role)
            if not isinstance(original,dict) or not isinstance(original.get('path'),str):continue
            raw=s.read(original)
            if raw is None:continue
            sha=hashlib.sha256(raw).hexdigest()
            pinned=output/'input-manifests'/'entries'/(role+'-'+sha+'.json')
            atomic_write(pinned,raw,immutable=True)
            shared[role]={'path':str(pinned),'sha256':sha,'origin':{'path':str(s.resolve(original['path'])),'sha256':sha}}
            try:
                entry=strict_json(raw)
                updated=entry.get('updated_at_utc',entry.get('updated_at')) if isinstance(entry,dict) else None
                if timestamp(updated)>timestamp(cutoff):cutoff=updated
            except (TypeError,ValueError):pass
        config['statistics_cutoff']=cutoff
        if not s.finish():raise ValueError('handoff_changed_during_capture; inputs remain pending, no view published')
        manifest=output/'input-manifests'/('sources-'+digest(config)+'.json')
        atomic_write(manifest,json_bytes(config),immutable=True)
    return generate_overview(manifest,store,output)


def generate_overview(config_path,store,output):
    config_path=pathlib.Path(config_path).resolve();output=pathlib.Path(output).resolve()
    with store_writer(store) as root:
        latest=output/'latest.json'
        s=Snapshot(root,base=config_path.parent,forbidden_input_paths=[latest])
        config=s.json({'path':str(config_path)})
        if not isinstance(config,dict) or config.get('schema_version')!='buildbench.overview-config.v1':raise ValueError('unknown_overview_config')
        timestamp(config.get('statistics_cutoff'))
        config,adopted,upstream_pending=adopt_shared_inputs(config,s)
        cov_config={**config['coverage'],'statistics_cutoff':config['statistics_cutoff']}
        coverage=build_coverage(cov_config,s)
        experiments=[];pending=list(config.get('pending_deliveries',[]))+upstream_pending;export_views=[]
        experiment_files={}
        for spec in config.get('experiments',[]):
            try:
                for name in ['freeze.json','local-rounds.json','final-selection.json','final-upload-intent.json','final-upload-reconciliation.json']:
                    if (pathlib.Path(spec['run'])/name).resolve()==latest.resolve():raise ValueError('input_overlaps_output:'+str(latest))
                c=capture_runner(spec['run'],config['scoring'],cov_config['catalog'],config['statistics_cutoff'],experiment_id=spec['experiment_id'])
                base=c['inputs'][-1] if c['inputs'] and c['inputs'][-1]['format']=='evident-final-official-reconciliation-observation-v1' else None
                if base:
                    for prior in spec.get('previous_reconciliations',[]):
                        c['inputs'].insert(-1,{**base,**prior})
                index=s.json(spec['official_index']) if spec.get('official_index') else None
                if isinstance(index,dict) and base:
                    for cid,terminal in sorted(index.get('official_terminal_receipts',{}).items()):
                        c['inputs'].append({**base,**terminal,'format':'evident-final-official-terminal-observation-v1',
                                            'reconciliation':{'path':base['path'],'sha256':base['sha256']},'case_ids':[cid],'kinds':['official']})
                cfg_path=output/'input-snapshots'/(digest(c)+'.json')
                atomic_write(cfg_path,json_bytes(c),immutable=True)
                expstore=root/'experiment-stores'/spec['experiment_id']
                sid=import_experiment(cfg_path,expstore,forbidden_input_paths=[latest])
                saved=load_snapshot(expstore,sid)
                es=Snapshot(expstore,base=saved['base'],frozen_files=saved['files']);es.issues.extend(saved['issues']);es.unresolved_inputs.extend(saved.get('unresolved_inputs',[]))
                identity_valid=saved['spec_valid'] and saved.get('identity_valid',True) and es.read(c['identity']['scoring']) is not None and all(es.read(r) is not None for r in c.get('identity_evidence',[]))
                summary=summarize(c,saved['events'] if identity_valid else [],es)
                summary.update(snapshot_id=sid,tool_source_sha256=saved['tool_source_sha256'],evidence_index=saved['files'],provenance=c.get('provenance',{}))
                experiments.append(summary)
                experiment_files.update(saved['files'])
            except (ValueError,OSError,KeyError,TypeError) as exc:
                if str(exc).startswith(('input_overlaps_store:','input_overlaps_output:')):raise
                s.issue('experiment_import_pending',spec.get('run'),experiment_id=spec.get('experiment_id'),detail=str(exc))
                pending.append({'kind':'experiment','experiment_id':spec.get('experiment_id'),'status':'待导入','reason':str(exc)})
        for source in config.get('runner_exports',[]):
            raw=s.json(source)
            if raw is None:
                pending.append({'kind':'runner_export','path':source.get('path'),'status':'待导入','reason':'not_published_or_incomplete'});continue
            view=inspect_runner_export(raw,source,s);export_views.append(view)
            # The producer export lacks Agent Git/ZIP/model/complete scoring identity.
            # Preserve facts without inventing a frozen scoring experiment.
            pending.append({'kind':'runner_export_experiment_binding','path':source.get('path'),'status':'待定',
                            'reason':'execution facts inspected; explicit complete frozen experiment and check evidence required before scoring'})
        runner=coverage.get('runner_publication',{})
        pending.extend(runner.get('pending_deliveries',[]))
        history_ref=(config.get('coverage',{}).get('runner_publication') or {}).get('history')
        history=s.json(history_ref) if history_ref else None
        if not s.finish():raise ValueError('overview_input_changed_during_snapshot; retry only after producer publication')
        payload={'schema_version':'buildbench.overview.v1','statistics_cutoff':config['statistics_cutoff'],'coverage':coverage,
                 'experiments':experiments,'runner_exports':export_views,'historical_diagnostics':history,
                 'adopted_inputs':adopted,'pending_deliveries':pending,'issues':s.issues,'input_files':{**s.files,**experiment_files},'tool_source_sha256':tool_fingerprint()}
        if any(pathlib.Path(p).resolve()==latest.resolve() for p in payload['input_files']):raise ValueError('overview_output_overlaps_input')
        sid=s.save({'schema_version':'buildbench.overview-snapshot.v1','payload':payload})
        target=_write_view(payload,output/'views'/sid)
        result={'snapshot':sid,'output':str(target),'statistics_cutoff':config['statistics_cutoff']}
        atomic_write(latest,json_bytes(result))
        return result


def _write_view(value,target):
    target=pathlib.Path(target)
    if any(pathlib.Path(p).resolve().is_relative_to(target.resolve()) for p in value.get('input_files',{})):
        raise ValueError('overview_output_overlaps_input')
    write_coverage(value['coverage'],target/'coverage')
    issues=list(value['issues'])+list(value['coverage'].get('issues',[]))
    for exp in value['experiments']:
        write_summary(exp,target/'experiments'/exp['experiment_id'])
        issues.extend({'experiment_id':exp['experiment_id'],**i} for i in exp['issues'])
    lines=['# Build-Bench真实证据总览：当前进度','',f"统计截止：{value['statistics_cutoff']}。",'',
           '**未形成统一200例实验。覆盖台账和各次Agent实验分别展示，不拼接200例Agent最终成功率。**','',
           '## 200例覆盖','', '材料状态：'+counts_text(value['coverage']['material_counts'])+'。',
           '线上原样材料齐备：'+str(value['coverage'].get('online_exact_materials_complete_cases',0))+'/200。',
           '配置引用核验：'+counts_text(value['coverage'].get('configuration_counts',{}))+'。',
           '依赖库存齐全：'+str(value['coverage'].get('dependency_inventory_complete_cases',0))+'/200。',
           '路线接入：'+counts_text(value['coverage'].get('route_integration_counts',{}))+'。',
           '新Runner真实构建：'+counts_text(value['coverage'].get('real_build_validation_counts',{}))+'。',
           '[逐Case覆盖CSV](coverage/coverage.csv)；[覆盖说明](coverage/coverage.md)。','',
           '## 独立Agent实验','', '| 实验 | L/N 本地估计 | S/N 官网确认 | F | B | Q |', '| --- | --- | --- | --- | --- | --- |']
    for e in value['experiments']:
        c=e['counts'];lines.append(f"| [{e['experiment_id']}](experiments/{e['experiment_id']}/report.md) | {c['L']}/{c['N']} | {c['S']}/{c['N']} | {c['F']} | {c['B']} | {c['Q']} |")
    lines+=['','官网结果与日志归档分别记录：','']
    for e in value['experiments']:
        for case in e['cases']:
            if case.get('official_latest'):
                latest=case['official_latest']
                log_state={True:'已归档',False:'仍缺失',None:'未知'}.get(latest.get('full_log_obtained'),'未知')
                if case['official_status']=='succeeded':lines.append(f"- {case['case_id']}：官网结果已确认；完整公开日志{log_state}。本地原始观察独立保留。")
    lines+=['','## 缺证与待导入','',f'问题{len(issues)}项；待导入/待定交付{len(value["pending_deliveries"])}项。',
            '未知格式、身份冲突和必需缺证保留待定。官网完整日志缺失另列，不自动撤销已核实的终态。','',
            '[问题清单](issues.json)；[待导入清单](pending-imports.json)；[采用的发布版本](adopted-inputs.json)；[输入版本与哈希](input-files.json)；[新Runner原始输出检查](runner-exports.json)。','',
            '历史诊断/环境验收/历史候选重放仅作对照，不计当前Agent成功。示例不冒充真实小批。没有执行Agent、模型、VM、构建或官网操作。','']
    files={'总览.md':('\n'.join(lines)+'\n').encode(),'overview.json':json_bytes(value),'issues.json':json_bytes(issues),
           'pending-imports.json':json_bytes(value['pending_deliveries']),'input-files.json':json_bytes(value['input_files']),
           'adopted-inputs.json':json_bytes(value.get('adopted_inputs',{})),
           'runner-exports.json':json_bytes(value['runner_exports']),'historical-diagnostics.json':json_bytes(value['historical_diagnostics'])}
    for name,data in files.items():atomic_write(target/name,data,immutable=True)
    return target


def render_overview(store,sid,output):
    if len(sid)!=64 or any(c not in '0123456789abcdef' for c in sid):raise ValueError('invalid_overview_snapshot')
    raw=(pathlib.Path(store)/'snapshots'/(sid+'.json')).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=sid:raise ValueError('overview_snapshot_corrupt')
    saved=strict_json(raw)
    if saved.get('schema_version')!='buildbench.overview-snapshot.v1':raise ValueError('unknown_overview_snapshot')
    return _write_view(saved['payload'],pathlib.Path(output)/'views'/sid)
