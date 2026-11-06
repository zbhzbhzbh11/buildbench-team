"""Free fixed-200 exercise. Synthetic source, Agent results and website; never real scores."""
import argparse
from collections import Counter
import hashlib
import io
from pathlib import Path
import socket
import subprocess
import sys
import tarfile
from unittest.mock import patch
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.evident_eval import case_catalog as c, case_batch as b
from tools.evident_eval import official_validation as official
from tools.evident_eval.source import save
from tools.evident_eval.validation_rounds import RoundBatch
from tools.evident_eval.validation_rounds_service import ServiceRuntime
from tools.evident_eval.validation_rounds_vm import validate_agent_request

ORDERED_SHA='3e126c41d33af7be6a7aa4e5465b309bd7bef7beed5f2086c76af0d271900894'


class SyntheticAgent:
    simulation=True

    def __init__(self,root,index):
        self.root=root;self.index=index
        root.mkdir(exist_ok=True)

    def admit_agent(self,config,cid):
        return {'allowed':True}

    def perform_agent(self,request,directory):
        validate_agent_request(request)
        i=self.index[request['case_id']];number=request['round']
        if number>1:
            prior=request['feedback']
            c.need(prior['actionable'] and prior['case_id']==request['case_id']
                and prior['round']==number-1 and prior['candidate_sha256']==request['input_candidate_sha256'],
                'fixture_continuation_crossed_identity')
        state=('unchanged' if 170<=i<180 else 'delivery_failed' if 185<=i<190 else
               'timeout' if 190<=i<195 else 'input_blocked' if i>=195 else 'candidate_saved')
        out=dict(state='completed',task_id=request['task_id'],binding=c.digest(request),
            model_request_states=[{'status':'simulated_settled','request_id':'fixture-'+request['task_id']}],
            delivery_status=state,actual_Agent_executed=False)
        if state=='candidate_saved':
            stage=self.root/request['task_id'][:16];stage.mkdir()
            src=stage/'fixture_1.tar.xz'
            content=(request['case_id']+':'+str(1 if 180<=i<185 else number)).encode()
            with tarfile.open(src,'w:xz') as archive:
                info=tarfile.TarInfo('fixture-1/README');info.mode=0o644;info.size=len(content)
                archive.addfile(info,io.BytesIO(content))
                link=tarfile.TarInfo('fixture-1/source-link');link.type=tarfile.SYMTYPE;link.linkname='README'
                archive.addfile(link)
            dsc=stage/'fixture_1.dsc'
            dsc.write_text('Format: 3.0 (native)\nSource: fixture\nVersion: 1\nChecksums-Sha256:\n '
                + c.sha(src)+' '+str(src.stat().st_size)+' '+src.name+'\n',encoding='utf-8')
            out['candidate']=dict(case_id=request['case_id'],round=number,origin='this_experiment',
                net_modified=True,tree_sha256=c.sha(src),archive=b.ref(src),
                delivery=dict(status='verified',source_origin='this_experiment',dsc=str(dsc),dsc_sha256=c.sha(dsc),
                    source_files=[dict(name=src.name,bytes=src.stat().st_size,sha256=c.sha(src))]))
        b.once(self.root/(request['task_id']+'.json'),out)
        return out

    def observe_agent(self,request,directory):
        saved=self.root/(request['task_id']+'.json')
        return dict(state='completed',result=c.read(saved)) if saved.exists() else dict(state='unknown')


class SyntheticWebsite:
    simulation_only=True

    def __init__(self,root,index):
        self.root=root;self.index=index;self.crash=False
        root.mkdir(exist_ok=True)

    def path(self,intent):
        return self.root/(intent['intent_id'][:24]+'.json')

    def submit(self,intent):
        path=self.path(intent)
        c.need(not path.exists(),'fixture_duplicate_upload')
        b.once(path,dict(intent=intent,upload_id='fixture-upload-'+intent['intent_id'][:12],
            task_id='fixture-task-'+intent['intent_id'][:12],status='queued',release=False))
        if self.crash:raise ConnectionError('simulated loss after site acceptance')
        return self.observe(intent)

    def observe(self,intent):
        path=self.path(intent)
        if not path.exists():return None
        saved=c.read(path);c.need(saved['intent']==intent,'fixture_upload_binding_changed')
        task=saved['task_id'];status=saved['status'];rows=[]
        for row in intent['candidates']:
            i=self.index[row['case_id']];r=row['round']
            meta=dict(case_id=row['case_id'],round=r,candidate_sha256=row['candidate_sha256'])
            if status=='queued':
                result=dict(status='queued')
            elif i==0 and not saved['release']:
                result=dict(status='running')
            elif 150<=i<160:
                result=dict(status='system_error',phase='preparation')
            elif 160<=i<170 and not saved['release']:
                result=dict(status='build_failed',phase='compile')
            elif i<80 or (80<=i<130 and r>=2) or (130<=i<140 and r==3):
                result=dict(status='succeeded',artifact_evidence=dict(verified=True,
                    task_id=task,candidate_sha256=row['candidate_sha256']))
            else:
                result=dict(status='build_failed',category='source_failure',phase='compile',has_log=True,
                    log_completeness='public_excerpt',evidence_context=dict(excerpt='fixture.c:42: error: fixture-only',
                        reason='synthetic compiler diagnostic in current Case'),structured_evidence=dict(
                        kind='compiler_diagnostic',source='official',phase='compile',location='fixture.c:42'))
            rows.append(meta | result)
        return dict(intent_id=intent['intent_id'],bundle_sha256=intent['bundle_sha256'],
            upload_id=saved['upload_id'],task_id=task,cases=rows,
            status='running' if any(row['status']=='running' for row in rows) else status)

    def fetch_log(self,receipt,destination):
        destination.write_bytes(b'fixture.c:42: error: fixture-only\n')
        return {'completeness':'public_excerpt'}


def rehearsal(root,ids):
    root.mkdir(parents=True,exist_ok=False)
    idx={cid:i for i,cid in enumerate(ids)}
    cfg=dict(schema='buildbench-validation-rounds-config-v1',experiment_id='runner200-rehearsal-only',
        execution_enabled=False,website_write_enabled=False,max_rounds=3,agent_total_seconds=1200,
        mode='official',stop_goal='official_confirmed',official_submission='operator_batch',
        allowed_roots=[str(root)],registry_root=str(root/'reg'),max_validation_attempts=2,
        cases=[dict(case_id=cid,original_sha256=c.digest(['synthetic-input',cid]),
            local=dict(qualified=False,evidence=[]),
            official=dict(qualified=True,evidence=['simulated-suite-only'],suite_id='fixture')) for cid in ids])
    contract=dict(experiment_id=cfg['experiment_id'],suite='fixture',supported_suites=['fixture'],
        supported_cases=ids,max_bundle_bytes=2*1024*1024,max_batch_size=20,max_active_tasks=1,active_tasks=1)
    save(root/'unknown-reservation.json',{'request_id':'fixture-external-unsettled','status':'unknown'})
    reservation=c.sha(root/'unknown-reservation.json')

    def runtime():
        website=SyntheticWebsite(root/'w',idx)
        agent=SyntheticAgent(root/'a',idx)
        return ServiceRuntime(cfg,backend=agent,
            official_adapter=official.OfficialAdapter(root/'o',contract,website,simulation=True),simulation=True),website

    batch=RoundBatch.create(root/'b',cfg,simulation=True)
    service,website=runtime();batch.run(service)
    c.need(len(list((root/'a').glob('*.json')))==200,'fixture_missing_R1')
    pending=set();finished_groups=[];groups=0
    for number in (1,2,3):
        pool=[cid for cid in ids if (row:=batch.case(cid))['rounds'] and
            row['rounds'][-1]['round']==number and row.get('reason')=='official_waiting_for_bundle']
        for offset in range(0,len(pool),20):
            subset=pool[offset:offset+20];groups+=1
            target=root/('g%02d.zip'%groups)
            batch.make_official_bundle(subset,target,suite_id='fixture')
            with zipfile.ZipFile(target) as z:
                c.need(all(e.create_system==3 and (e.external_attr>>16)==0o100644
                    for e in z.infolist() if e.filename!='manifest.json'),'fixture_ZIP_permissions')
            plan=batch.plan_official_group(target)
            if groups==1:
                c.need(batch.submit_official_group(service,target)['status']=='slot_wait','fixture_missing_slot_wait')
                service.official_adapter.contract['active_tasks']=0
                website.crash=True
            result=batch.submit_official_group(service,target)
            if groups==1:
                c.need(result['status']=='unknown','fixture_did_not_lose_receipt')
                contract['active_tasks']=0
                service,website=runtime();batch=RoundBatch(root/'b')
                batch.run(service)
                c.need(len(list(website.root.glob('*.json')))==1,'fixture_recovery_duplicated_upload')
            intent_path=service.official_adapter.intent_path(plan['intent_id'])
            intent=c.read(intent_path);path=website.path(intent);saved=c.read(path)
            saved.update(status='completed',release=(groups!=1 and not any(160<=idx[cid]<170 and number==1 for cid in subset)))
            save(path,saved);batch.run(service)
            if not saved['release']:
                c.need(not any(len(batch.case(cid)['rounds'])>number for cid in subset if idx[cid]==0 or 160<=idx[cid]<170),
                    'fixture_started_without_feedback')
                if groups==1:
                    c.need(batch.case(subset[1])['state']=='passed_official' and batch.case(subset[0])['state']=='waiting',
                        'fixture_long_tail_blocked_unrelated_terminal')
                pending.add(groups)
                saved['release']=True;save(path,saved);batch.run(service)
            finished_groups.append(dict(cases=len(subset),round=number,zip=b.ref(target),
                intent_id=plan['intent_id'],intent_sha256=plan['intent_sha256'],upload_id=saved['upload_id'],task_id=saved['task_id']))
    export=batch.export()
    before=(len(list((root/'a').glob('*.json'))),len(list((root/'w').glob('*.json'))))
    service,_=runtime();batch=RoundBatch(root/'b');batch.run(service);batch.run(service)
    after=(len(list((root/'a').glob('*.json'))),len(list((root/'w').glob('*.json'))))
    c.need(before==after and batch.export()==export and c.sha(root/'unknown-reservation.json')==reservation,
        'fixture_resume_changed_existing_facts')
    counts=dict(Counter(row['state'] for row in export['cases']))
    c.need(after==(315,15) and counts==dict(passed_official=140,rounds_exhausted=20,blocked=10,
        unchanged=10,duplicate=5,delivery_failed=5,timeout=5,input_blocked=5),'fixture_final_outcome_mismatch')
    save(root/'export.json',export);save(root/'compat-export.json',batch.compat_export())
    report=dict(schema='buildbench-runner200-rehearsal-v1',simulation_only=True,actual_Agent_executed=False,
        fixed_denominator=200,agent_stages=after[0],official_upload_intents=after[1],
        official_case_validations=sum(len(r['validations']) for row in export['cases'] for r in row['rounds']),
        groups=finished_groups,simulated_outcomes=counts,missing_or_long_tail_groups=sorted(pending),
        duplicate_uploads_after_recovery=0,duplicate_model_stages_after_recovery=0,unknown_fixture_preserved=True,
        real_provider_requests=0,real_website_uploads=0,real_full_builds=0)
    save(root/'report.json',report)
    print('200 rehearsal:',counts,'mock stages/uploads:',after)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixed_ids',type=Path);parser.add_argument('new_output',type=Path)
    args=parser.parse_args()
    raw=args.fixed_ids.read_bytes();ids=raw.decode().splitlines()
    c.need(hashlib.sha256(raw).hexdigest()==ORDERED_SHA and len(ids)==len(set(ids))==200,'incorrect_public200_roster')
    root=args.new_output.resolve();c.need(root.drive.upper()=='D:','D_drive_output_required')
    def forbidden(*args,**kwargs):
        raise AssertionError('free_rehearsal_external_IO_forbidden')
    original=Path.open
    def isolated_open(path,*args,**kwargs):
        if not path.resolve().is_relative_to(root):
            raise AssertionError('free_rehearsal_external_file_forbidden')
        return original(path,*args,**kwargs)
    with patch.object(socket,'create_connection',forbidden),patch.object(socket.socket,'connect',forbidden), \
         patch.object(subprocess,'Popen',forbidden),patch.object(Path,'open',isolated_open):
        rehearsal(root,ids)


if __name__=='__main__':
    main()
