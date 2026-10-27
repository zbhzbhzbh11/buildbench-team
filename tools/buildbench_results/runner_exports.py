"""Readers for the published Runner contract. No Runner imports or execution."""
import copy

from .identity import is_sha


def read_runner_publication(refs,material_catalog_sha,snapshot):
    h=snapshot.json(refs.get('handoff'));p=snapshot.json(refs.get('publication'))
    check=snapshot.json(refs.get('material_check')) if refs.get('material_check') else None
    result={'status':'pending','cases':{},'new_real_builds':None,'pending_deliveries':[],'raw_handoff':h,'raw_publication':p}
    if not isinstance(h,dict) or h.get('schema')!='buildbench-runner-handoff-v1' or not isinstance(p,dict) or p.get('schema')!='buildbench-runner-publication-v1' or not is_sha(p.get('HEAD'),40) or p.get('HEAD')!=p.get('remote_HEAD'):
        snapshot.issue('runner_publication_unverified',refs.get('handoff',{}).get('path'))
        return result
    result.update(status='published',runner_commit=p['HEAD'],new_real_builds=p.get('new_real_Case_builds'))
    if not isinstance(check,dict) or check.get('schema')!='buildbench-material-import-check-v1' or check.get('publication_state')!='final' or check.get('input_sha256')!=material_catalog_sha or check.get('execution_started') is not False:
        snapshot.issue('runner_final_material_check_pending',refs.get('material_check',{}).get('path'))
    else:
        for row in check.get('cases',[]):
            if not isinstance(row,dict) or not isinstance(row.get('case_id'),str):continue
            cid=row['case_id']
            if cid in result['cases']:
                snapshot.issue('runner_material_duplicate_case',case_id=cid);result['cases'][cid]={'configuration_status':'pending','route_integration_status':'pending'};continue
            state=row.get('status')
            if state not in {'configuration_references_checked_execution_blocked','blocked_materials'}:
                snapshot.issue('runner_material_status_unknown',case_id=cid);state='pending'
            result['cases'][cid]={'configuration_status':state,
                'route_integration_status':'not_admitted' if row.get('runner_execution_admitted') is False else 'pending',
                'real_build_validation_status':'not_run_by_new_runner','runner_material_reasons':row.get('reasons',[]),
                'runner_material_uncertainties':row.get('uncertainties',[]),'runner_material_raw':row}
    if not h.get('new_real_Cases_integrated'):
        result['pending_deliveries'].append({'kind':'new_small_batch_runner_export','status':'待导入','reason':'已发布handoff没有新增真实Case或真实小批export；不等待、不轮询、不使用示例冒充实跑'})
    return result


def inspect_runner_export(raw,source,snapshot):
    result={'status':'pending','agent_score_eligible':False,'cases':[],'raw_export':raw,'source':source}
    if not isinstance(raw,dict) or raw.get('schema')!='buildbench-runner-export-v1' or raw.get('semantics')!='execution_facts_and_diagnostics_only' or not is_sha(raw.get('freeze_sha256')):
        snapshot.issue('runner_export_unknown_schema',source.get('path'));return result
    ids=raw.get('fixed_case_ids');cases=raw.get('cases')
    if not isinstance(ids,list) or not all(isinstance(cid,str) for cid in ids) or len(ids)!=len(set(ids)) or not isinstance(cases,list):
        snapshot.issue('runner_export_fixed_set_invalid',source.get('path'));return result
    purpose=raw.get('purpose')
    eligible=False
    # v1 normally has no purpose or Agent/model identity: that is an explicit
    # evidence gap, not permission to infer a current-Agent experiment.
    result.update(status='inspected',agent_score_eligible=eligible,run_id=raw.get('run_id'),freeze_sha256=raw['freeze_sha256'],
                  eligibility_reason='export facts alone omit the complete Agent/model/environment experiment binding')
    seen=set()
    for case in cases:
        if not isinstance(case,dict):snapshot.issue('runner_export_case_invalid',source.get('path'));continue
        cid=case.get('case_id');valid=(isinstance(cid,str) and cid in ids and cid not in seen and case.get('schema')=='buildbench-case-state-v1' and case.get('freeze_sha256')==raw['freeze_sha256'])
        seen.add(cid) if isinstance(cid,str) else None
        rounds=case.get('rounds',[]);attempts=0
        if not isinstance(rounds,list) or len(rounds)>3:valid=False;rounds=[]
        for number,row in enumerate(rounds,1):
            if not isinstance(row,dict) or row.get('round')!=number:valid=False;continue
            agent=row.get('agent');candidate=row.get('candidate')
            if not isinstance(agent,dict) or not isinstance(candidate,dict):valid=False
            agent=agent if isinstance(agent,dict) else {}
            candidate=candidate if isinstance(candidate,dict) else {}
            request=agent.get('request',{}) if isinstance(agent,dict) else {}
            if not isinstance(request,dict):valid=False;request={}
            if request.get('case_id')!=cid or request.get('round')!=number:valid=False
            builds=row.get('builds',[])
            if not isinstance(builds,list):valid=False;continue
            for attempt,build in enumerate(builds,1):
                attempts+=1
                if not isinstance(build,dict):valid=False;continue
                req=build.get('request')
                if not isinstance(req,dict):valid=False;req={}
                if build.get('attempt')!=attempt or req.get('attempt')!=attempt or req.get('round')!=number or req.get('case_id')!=cid or req.get('input_candidate_sha256')!=candidate.get('tree_sha256'):
                    valid=False
                diagnosis=build.get('diagnosis')
                if not isinstance(diagnosis,dict):valid=False;diagnosis={}
                category=diagnosis.get('category')
                if diagnosis and (diagnosis.get('schema')!='buildbench-build-diagnosis-v1' or not isinstance(category,str) or category not in {'source_failure','environment_blocked','runner_blocked','undetermined','passed'}):valid=False
        if not isinstance(case.get('state'),str) or case['state'] not in {'ready','running','passed','unchanged','duplicate','no_legal_delivery','agent_error','rounds_exhausted','policy_rejected','environment_blocked','runner_blocked','undetermined'}:valid=False
        if not valid:snapshot.issue('runner_export_case_identity_pending',source.get('path'),case_id=cid);result['status']='pending'
        result['cases'].append({'case_id':cid,'identity_status':'matched' if valid else 'pending','state':case.get('state'),
            'agent_rounds':len(rounds),'build_attempt_count':attempts,'rounds':copy.deepcopy(rounds),
            'agent_score_eligible':eligible and valid,'website_submission':raw.get('website_submission'),'raw_case':case})
    if seen!=set(ids):snapshot.issue('runner_export_missing_frozen_cases',source.get('path'));result['status']='pending'
    return result
