"""Single-writer external-feedback rounds. Never builds, diagnoses, or edits source.

Official UI uploads are deliberately separate from paid Agent execution. Immutable
upload intents close the uncertain-outcome retry window; reconcile them with a
real website receipt before continuing. A local receipt is archived evidence,
not an assertion that server bytes were independently downloaded.
"""
import argparse
import contextlib
import copy
import datetime
import hashlib
import json
import math
import pathlib
import re
import shutil
import subprocess
import time
from urllib.parse import urlparse, parse_qs

from .source import (save, sha, inventory, prepare_case, clean_replay,
                     command, make_bundle)

REPO = pathlib.Path(__file__).resolve().parents[2]


def read(path):
    return json.loads(pathlib.Path(path).read_text(encoding='utf-8-sig'))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def once(path, value):
    """Caller holds the experiment lock. Never replace a prior observation."""
    path = pathlib.Path(path)
    if path.exists():
        if read(path) != value:
            raise ValueError('immutable_receipt_conflict:'+str(path))
    else:
        save(path, value)
    return value


@contextlib.contextmanager
def writer(run):
    import os
    run = pathlib.Path(run)
    with (run/'.platform-rounds.lock').open('a+b') as lock:
        try:
            if os.name == 'nt':
                import msvcrt
                if not lock.seek(0,2): lock.write(b'0'); lock.flush()
                lock.seek(0); msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, OSError):
            raise ValueError('platform_rounds_writer_already_active') from None
        try:
            yield
        finally:
            if os.name == 'nt':
                lock.seek(0); msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)


def official_url(value, page):
    parsed = urlparse(value)
    if (parsed.scheme != 'https' or parsed.netloc != 'matrix.cstcloud.cn'
            or parsed.path != '/build-bench/'+page):
        raise ValueError('official_evidence_url_required')
    return parsed


def evidence_files(rows):
    if not rows:
        raise ValueError('original_official_evidence_required')
    for item in rows:
        import os
        name=item['path']
        path=pathlib.Path('D:'+name[6:] if os.name=='nt' and name.startswith('/mnt/d/') else name)
        if path.is_symlink() or not path.is_file() or sha(path) != item['sha256']:
            raise ValueError('official_evidence_changed')


def require_smoke(config):
    """Fail before credential lookup, model initialization or request reservation."""
    receipt = config.get('hosted_smoke_receipt')
    if not receipt or not pathlib.Path(receipt).is_file():
        raise ValueError('exact_zip_hosted_smoke_required')
    if sha(receipt) != config.get('hosted_smoke_receipt_sha256'):
        raise ValueError('hosted_smoke_receipt_changed')
    value = read(receipt)
    official_url(value.get('source_url',''), 'my-submissions.html')
    if (value.get('zip_sha256') != config.get('package_sha256')
            or sha(config['agent_package']) != config['package_sha256']
            or not value.get('submission_id') or not value.get('run_id','').startswith('hosted-')
            or any(value.get(name) != 'passed' for name in (
                'status','model_access','agent_execution','independent_final_validation'))):
        raise ValueError('exact_zip_three_stage_smoke_not_passed')
    evidence_files(value.get('evidence'))
    return value


def require_log_audit(config):
    """An actual archived prior failed-task log must be read before paid batches."""
    import zipfile
    path=config.get('log_archive_audit')
    if not path or not pathlib.Path(path).is_file():raise ValueError('prior_failure_log_archive_audit_required')
    if sha(path)!=config.get('log_archive_audit_sha256'):raise ValueError('log_archive_audit_changed')
    value=read(path)
    parsed=official_url(value['source_url'],'development-validation-run.html')
    if (value.get('status')!='verified' or value.get('diagnostically_usable') is not True
            or value.get('failure_class')!='source_failure' or not value.get('error_excerpt')
            or parse_qs(parsed.query).get('run')!=[value['task_id']]):
        raise ValueError('prior_failure_log_not_diagnostic')
    evidence_files(value.get('evidence'))
    evidence_files([{'path':value['log_path'],'sha256':value['log_sha256']},
                    {'path':value['uploaded_bundle_path'],'sha256':value['uploaded_bundle_sha256']}])
    log=pathlib.Path(value['log_path']).read_text(encoding='utf-8',errors='replace')
    if value['error_excerpt'] not in log:raise ValueError('diagnostic_excerpt_not_in_archived_log')
    with zipfile.ZipFile(value['uploaded_bundle_path']) as z:
        manifest=json.loads(z.read('manifest.json'))
        case=next(c for c in manifest['cases'] if c['case_id']==value['case_id'])
        names=[n for n in z.namelist() if n.startswith(case['worktree']+'/input/') and n.endswith('.dsc')]
        if len(names)!=1 or hashlib.sha256(z.read(names[0])).hexdigest()!=value['candidate_dsc_sha256']:
            raise ValueError('archived_log_uploaded_source_identity_mismatch')
    return value


def require_price_window(config,seconds,now=None):
    """A frozen tariff window must cover the entire paid Agent episode."""
    expiry=config.get('pricing_valid_until_utc')
    if not expiry:raise ValueError('verified_pricing_window_required')
    end=datetime.datetime.fromisoformat(expiry.replace('Z','+00:00'))
    now=now or datetime.datetime.now(datetime.timezone.utc)
    if config.get('pricing_valid_from_utc'):
        start=datetime.datetime.fromisoformat(config['pricing_valid_from_utc'].replace('Z','+00:00'))
        if start.tzinfo is None:raise ValueError('verified_pricing_window_start_timezone_required')
        if now<start:raise ValueError('verified_pricing_window_not_started_no_paid_start')
    if end.tzinfo is None or (end-now).total_seconds()<seconds+5:
        raise ValueError('verified_pricing_window_insufficient_no_paid_start')


def authorize_200(ledger, receipt):
    """One explicit migration of the existing shared book, no new empty ledger.

    Existing 100-CNY configs continue to fail closed against the expanded book.
    Preserve the exact records prefix and unknown reservations under its lock.
    """
    import sys
    agent = REPO/'agents/evident-buildbench'
    sys.path.insert(0, str(agent))
    from src.budget import Ledger
    ledger, receipt = pathlib.Path(ledger), pathlib.Path(receipt)
    if not ledger.is_file():
        raise ValueError('existing_shared_ledger_required')
    current = read(ledger)
    if receipt.exists():
        old = read(receipt)
        if current['limit_cny'] != 200 or current['records'][:old['records_count']] != old['records_prefix']:
            raise ValueError('budget_migration_prefix_changed')
        return old
    intent_path=pathlib.Path(str(receipt)+'.intent.json')
    if current['limit_cny']==200 and intent_path.exists():
        old=read(intent_path)
        if current['records']!=old['records_prefix']:
            raise ValueError('budget_migration_prefix_changed')
        return once(receipt,old)
    if current['limit_cny'] != 100:
        raise ValueError('budget_migration_requires_original_100_book')
    raw = Ledger(ledger,100)
    with raw.lock():
        before_bytes = ledger.read_bytes(); before = raw.load()
        value = {'authorization_kind':'user-platform-rounds-200cny','previous_limit_cny':100,
            'limit_cny':200,'ledger':str(ledger.resolve()),'records_count':len(before['records']),
            'records_prefix':copy.deepcopy(before['records']),
            'previous_book_sha256':hashlib.sha256(before_bytes).hexdigest()}
        # Write-ahead evidence makes a crash between journal and mutation auditable.
        once(str(receipt)+'.intent.json', value)
        after = {**before, 'limit_cny':200}; raw.save(after)
        if read(ledger)['records'] != before['records']:
            raise ValueError('budget_migration_records_changed')
        once(receipt,value)
        return value


def next_round(rows):
    if not rows:
        return 1
    row = rows[-1]
    feedback = row.get('validation',{})
    if (row['round'] < 3 and row['status'] == 'delivered'
            and feedback.get('status') in ('build_failed','timeout') and feedback.get('actionable') is True):
        return row['round']+1
    return None


def validate_feedback(row, value):
    parsed = official_url(value['source_url'], 'development-validation-run.html')
    if (not re.fullmatch(r'DV-[A-Za-z0-9-]+',value['task_id'])
            or parse_qs(parsed.query).get('run') != [value['task_id']]
            or value['case_id'] != row['case_id'] or value['round'] != row['round']
            or value['dsc_sha256'] != row['delivery']['dsc_sha256']):
        raise ValueError('official_candidate_binding_mismatch')
    evidence_files(value.get('evidence'))
    if value['status'] not in ('queued','pending','success','build_failed','environment_error','timeout'):
        raise ValueError('invalid_official_status')
    for name in ('build_seconds','queue_seconds','download_seconds'):
        number = value.get(name)
        if number is not None and (type(number) not in (int,float) or not math.isfinite(number) or number < 0):
            raise ValueError('invalid_official_timing')
    if value.get('actionable'):
        if value['status'] not in ('build_failed','timeout'):
            raise ValueError('only_source_failure_may_be_actionable')
        log = pathlib.Path(value.get('log_path',''))
        if log.is_symlink() or not log.is_file() or not log.stat().st_size or sha(log) != value.get('log_sha256'):
            raise ValueError('actionable_full_log_required')
        if value.get('log_complete') is not True:
            raise ValueError('complete_usable_log_required')
    if value['status']=='timeout':
        diagnosis=value.get('timeout_diagnosis',{})
        if diagnosis.get('phase') not in ('preparation','compilation','tests','unknown'):
            raise ValueError('timeout_phase_required')
        if value.get('actionable') and (diagnosis['phase']=='unknown'
                or diagnosis.get('source_problem') is not True or not diagnosis.get('evidence')):
            raise ValueError('timeout_requires_actionable_source_diagnosis')
    if value['status']=='success' and not value.get('artifacts'):
        raise ValueError('success_requires_official_artifact_evidence')


def state(run, config):
    path = pathlib.Path(run)/'rounds.json'
    return read(path) if path.exists() else {'schema':'evident-platform-rounds-v1',
        'package_sha256':config['package_sha256'], 'cases':{cid:[] for cid in config['case_ids']}}


def frozen(run):
    from . import runner
    run = pathlib.Path(run); cfg = read(run/'run-config.json')
    if cfg != read(run/'freeze.json'):
        raise ValueError('platform_round_freeze_changed')
    commit = subprocess.check_output(['git','-C',str(REPO),'rev-parse','HEAD'],text=True).strip()
    cases = runner.evaluation_cases(cfg,run)
    runner.require_freeze(cfg, runner.package_path(run),list(cases),commit,cfg)
    if (cfg.get('external_max_rounds') != 3 or cfg['max_build_attempts'] != 0
            or cfg['controlled_runtime']['delivery_policy'] != 'after_delivery'
            or cfg['controlled_runtime']['agent_total_seconds'] != 1200
            or cfg.get('validation_source') != 'official_development_validation'):
        raise ValueError('platform_round_contract_changed')
    if sha(cfg['source_archive']) != cfg['source_archive_sha256']:
        raise ValueError('original_source_archive_changed')
    return cfg,cases


def prepare_round(archive, case, workspace, previous, rows, *,
                  feedback_source='official_development_validation',
                  feedback_validator=None, round_selector=None):
    """No patch replay: dpkg-source output already has quilt patches applied."""
    from .controlled_runtime import verified_delivery
    workspace = pathlib.Path(workspace)
    if not rows:
        prepare_case(archive,case,workspace)
        original_hash = digest(inventory(workspace/'original-source'))
    else:
        previous = pathlib.Path(previous)
        delivery = verified_delivery(previous, rows[-1]['delivery'])
        feedback = rows[-1]['validation']; (feedback_validator or validate_feedback)(rows[-1],feedback)
        if (round_selector or next_round)(rows) is None:
            raise ValueError('no_actionable_previous_round')
        if workspace.exists():raise ValueError('preserve_existing_round_workspace')
        (workspace/'input/source').mkdir(parents=True);(workspace/'output').mkdir()
        (workspace/'work').mkdir()
        dsc=pathlib.Path(delivery['dsc'])
        for path in [dsc,*[dsc.parent/ref['name'] for ref in delivery['source_files']]]:
            shutil.copy2(path,workspace/'input/source'/path.name)
        command(['dpkg-source','-x',str(workspace/'input/source'/dsc.name),str(workspace/'work/repo')],
                workspace,workspace/'output/extraction.log')
        if inventory(workspace/'work/repo') != inventory(dsc.parent/'roundtrip'):
            raise ValueError('next_round_not_exact_accepted_candidate')
        shutil.copytree(previous/'original-source',workspace/'original-source',symlinks=True)
        original_hash=rows[0]['original_hash']
        if digest(inventory(workspace/'original-source')) != original_hash:
            raise ValueError('original_identity_lost')
        shutil.copyfile(feedback['log_path'],workspace/'input/initial-build.log')
    history=[]
    for row in rows:
        prior=pathlib.Path(row['workspace'])
        trajectory=prior/'output/trajectory.json'
        history.append({'case_id':case['case_id'],'round':row['round'],
            'candidate_hash':row['delivery']['roundtrip_inventory_sha256'],
            'delivery':row['delivery'],'feedback':row.get('validation'),
            'quality':row['quality'],'trajectory':read(trajectory),'trajectory_sha256':sha(trajectory)})
        if row.get('quality_review') is not None:
            history[-1]['quality_review']=row['quality_review']
            history[-1]['quality_review_evidence']=row['quality_review_evidence']
    external={'number':len(rows)+1,'max_rounds':3,'case_id':case['case_id'],
        'original_hash':original_hash,'round_start_hash':digest(inventory(workspace/'work/repo')),
        'history':history,'log_sha256':sha(workspace/'input/initial-build.log')}
    if feedback_source!='official_development_validation':
        external['feedback_source']=feedback_source
    save(workspace/'input/external-history.json',external)
    save(workspace/'input/case.json',{**case,'external_round':external})
    return external


def finalize_row(workspace, row, rows):
    from .controlled_runtime import verified_delivery
    from .quality import review_candidate
    workspace=pathlib.Path(workspace); result=read(workspace/'output/case-result.json')
    if digest(inventory(workspace/'original-source'))!=row['original_hash']:
        raise ValueError('cumulative_quality_original_changed')
    row.update(result=result,agent_seconds=result.get('agent_wall_seconds'),
        cost_cny=result.get('cost_cny'),reserved_cny=result.get('reserved_cny'))
    # Failed/time-limited Agent runs cannot become delivered through post-exit salvage.
    if result['model_status'] != 'completed' or result.get('stop_reason') != 'model_finish':
        row['status']='delivery_failed';return row
    if result.get('agent_delivery',{}).get('status') != 'verified':
        row['status']='delivery_failed';return row
    row['delivery']=verified_delivery(workspace,result['agent_delivery'])
    row['replay']=clean_replay(workspace,workspace/'output/cumulative-clean-replay')
    row['quality']=review_candidate(workspace/'original-source',workspace/'work/repo')
    # Flags from earlier rounds survive metadata changes and undo/redo cycles.
    previous_flags=[f for old in rows for f in old.get('quality',{}).get('findings',[])]
    if previous_flags:
        flags={digest(f):f for f in previous_flags+row['quality']['findings']}
        row['quality']['findings']=list(flags.values())
        row['quality']['status']='rejected' if any(f['severity']=='rejected' for f in flags.values()) else 'review_required'
        row['quality']['valid_repair']=False
    row['status']='delivered'
    source_hash=row['delivery']['roundtrip_inventory_sha256']
    if any(old.get('delivery',{}).get('roundtrip_inventory_sha256')==source_hash for old in rows):
        row['status']='duplicate';row['reason']='unchanged_candidate_no_new_upload_or_round'
    return row


def run_batch(run,native,ids,round_number=None):
    from . import runner
    from .controlled_runtime import run_episode, authorization
    run,native=pathlib.Path(run),pathlib.Path(native)
    with writer(run):
        cfg,cases=frozen(run);require_smoke(cfg);require_log_audit(cfg);authorization(cfg,run)
        if set(ids)!=set(cases):raise ValueError('platform_rounds_requires_complete_frozen_case_list')
        book=state(run,cfg)
        pending=[next_round(rows) for rows in book['cases'].values()]
        if round_number is None:round_number=min((n for n in pending if n is not None),default=None)
        if round_number not in (1,2,3):return book
        # Per-Case progression: another Case's queue/build never blocks this one.
        agent=runner.snapshot(run,native)
        for cid in ids:
            if (run/'STOP').exists():break
            rows=book['cases'][cid]
            # Resume a completed process without any second model call.
            if rows and rows[-1]['status']=='running':
                row=rows[-1]; ws=pathlib.Path(row['workspace'])
                if (ws/'output/case-result.json').is_file() and (ws/'agent-process-receipt.json').is_file():
                    finalize_row(ws,row,rows[:-1]);save(run/'rounds.json',book);continue
                raise ValueError('interrupted_episode_requires_audit_no_model_replay:'+cid)
            if next_round(rows)!=round_number:continue
            ws=native/cid/('round-%d'%round_number)
            row={'case_id':cid,'round':round_number,'workspace':str(ws),'status':'running'}
            # Claim before extraction or process startup; crashes never cause blind reruns.
            rows.append(row);save(run/'rounds.json',book)
            try:
                external=prepare_round(cfg['source_archive'],cases[cid],ws,
                    rows[-2]['workspace'] if len(rows)>1 else None,rows[:-1])
                row.update(original_hash=external['original_hash'],round_start_hash=external['round_start_hash'])
                run_episode(ws,agent,cases[cid],run,cfg)
                finalize_row(ws,row,rows[:-1])
            finally:
                save(run/'rounds.json',book)
        report(run,cfg,book)
        return book


def bundle(run,number):
    """Prepare and claim one upload. Calling again returns the same intent."""
    run=pathlib.Path(run)
    with writer(run):
        cfg,cases=frozen(run);book=state(run,cfg)
        claimed={}
        for intent in sorted(run.glob('round-%d-*-upload-intent.json'%number)):
            value=read(intent)
            if sha(value['path'])!=value['sha256']:raise ValueError('upload_bundle_changed')
            for cid,dsc in value['dsc_sha256'].items():claimed[cid,dsc]=value
        exports=[]
        for rows in book['cases'].values():
            for row in rows:
                if row['round']==number and row['status']=='delivered' and not row.get('validation'):
                    from .controlled_runtime import verified_delivery
                    key=(row['case_id'],row['delivery']['dsc_sha256'])
                    if key not in claimed:
                        exports.append((row['case_id'],verified_delivery(pathlib.Path(row['workspace']),row['delivery'])))
        if not exports:
            outstanding={v['upload_id']:v for v in claimed.values()
                if not (run/(v['upload_id']+'-upload-receipt.json')).exists()}
            if len(outstanding)==1:return next(iter(outstanding.values()))
            raise ValueError('no_new_candidates_to_upload_reconcile_existing_intents')
        upload_id='round-%d-%s'%(number,digest([(cid,a['dsc_sha256']) for cid,a in exports])[:16])
        intent=run/(upload_id+'-upload-intent.json')
        target=run/(upload_id+'-candidates.zip')
        if target.exists():raise ValueError('partial_bundle_requires_audit')
        value=make_bundle(exports,target)
        value.update(round=number,upload_id=upload_id,dsc_sha256={cid:a['dsc_sha256'] for cid,a in exports},
            upload_state='intent_only_not_submitted',warning='Reconcile uncertain upload outcome; never auto-resubmit')
        once(intent,value)
        return value


def record_upload(run,number,receipt):
    run=pathlib.Path(run)
    with writer(run):
        value=read(receipt);upload_id=value['upload_id']
        if not re.fullmatch(r'round-%d-[a-f0-9]{16}'%number,upload_id):raise ValueError('invalid_upload_id')
        intent=read(run/(upload_id+'-upload-intent.json'))
        parsed=official_url(value['source_url'],'development-validation-run.html')
        if (sha(intent['path'])!=intent['sha256'] or value['bundle_sha256']!=intent['sha256']
                or set(value['case_ids'])!=set(intent['case_ids'])
                or parse_qs(parsed.query).get('run')!=[value['task_id']]):
            raise ValueError('official_upload_identity_mismatch')
        evidence_files(value.get('evidence'))
        once(run/(upload_id+'-upload-receipt.json'),value)


def record_feedback(run,receipt):
    run=pathlib.Path(run)
    with writer(run):
        cfg=read(run/'run-config.json');book=state(run,cfg);value=read(receipt)
        rows=book['cases'][value['case_id']];row=next(r for r in rows if r['round']==value['round'])
        upload_id=value['upload_id']
        if not re.fullmatch(r'round-%d-[a-f0-9]{16}'%value['round'],upload_id):raise ValueError('invalid_upload_id')
        upload=read(run/(upload_id+'-upload-receipt.json'))
        intent=read(run/(upload_id+'-upload-intent.json'))
        if (value['task_id']!=upload['task_id'] or value['case_id'] not in upload['case_ids']
                or intent['dsc_sha256'][value['case_id']]!=value['dsc_sha256']):
            raise ValueError('feedback_not_bound_to_upload')
        validate_feedback(row,value)
        path=run/'feedback'/value['case_id']/('round-%d'%value['round'])
        # Pending observations are append-only and do not replace terminal evidence.
        once(path/(digest(value)+'.json'),value)
        old=row.get('validation')
        if old and old['status'] not in ('pending','queued') and old!=value:
            raise ValueError('terminal_feedback_is_immutable')
        row['validation']=value
        if value['status']=='success':
            row['status']='succeeded' if row['quality']['valid_repair'] else 'quality_pending'
        save(run/'rounds.json',book);report(run,cfg,book)


def report(run,config,book):
    rows=[];rates=[]
    for cid,history in book['cases'].items():
        for number in range(1,4):
            row=next((r for r in history if r['round']==number),{})
            validation=row.get('validation',{})
            rows.append({'case_id':cid,'round':number,'state':row.get('status','not_run'),
                'package':validation.get('status','not_validated'),'quality':row.get('quality',{}).get('status'),
                'reason':row.get('reason') or row.get('result',{}).get('stop_reason'),
                'agent_seconds':row.get('agent_seconds'),'build_seconds':validation.get('build_seconds'),
                'queue_seconds':validation.get('queue_seconds'),'download_seconds':validation.get('download_seconds'),
                'timeout_diagnosis':validation.get('timeout_diagnosis'),
                'cost_cny':row.get('cost_cny'),'reserved_cny':row.get('reserved_cny')})
    for number in range(1,4):
        passes=sum(any(r['round']<=number and r.get('validation',{}).get('status')=='success' for r in h) for h in book['cases'].values())
        valid=sum(any(r['round']<=number and r['status']=='succeeded' for r in h) for h in book['cases'].values())
        rates.append({'through_round':number,'package_passes':passes,'valid_repairs':valid,
            'denominator':len(book['cases']),'quality_pending':sum(any(r['round']<=number and r['status']=='quality_pending' for r in h) for h in book['cases'].values()),
            'incomplete':any(not h or h[-1].get('validation',{}).get('status') in (None,'queued','pending') for h in book['cases'].values())})
    save(pathlib.Path(run)/'round-table.json',{'rates':rates,'rows':rows})
    from decimal import Decimal
    totals=[]
    for cid,history in book['cases'].items():
        def seconds(field):
            values=[r.get('validation',{}).get(field) for r in history if r.get('validation')]
            return None if not values or any(v is None for v in values) else sum(values)
        totals.append({'case_id':cid,'agent_seconds':sum(r.get('agent_seconds') or 0 for r in history),
            'build_seconds':seconds('build_seconds'),'queue_seconds':seconds('queue_seconds'),
            'download_seconds':seconds('download_seconds'),
            'settled_cny':str(sum((Decimal(r.get('cost_cny') or '0') for r in history),Decimal(0))),
            'reserved_cny':str(sum((Decimal(r.get('reserved_cny') or '0') for r in history),Decimal(0)))})
    save(pathlib.Path(run)/'case-totals.json',totals)
    table=['|Case|轮|状态|官网构建|质量|Agent 秒|构建秒|排队秒|费用|', '|---|---:|---|---|---|---:|---:|---:|---:|']
    table += ['|'+ '|'.join(str(r.get(k) if r.get(k) is not None else '未知') for k in
        ('case_id','round','state','package','quality','agent_seconds','build_seconds','queue_seconds','cost_cny'))+'|' for r in rows]
    (pathlib.Path(run)/'round-table.md').write_text('\n'.join(table)+'\n',encoding='utf-8')
    save(pathlib.Path(run)/'handoff.json',{'schema':'evident-platform-handoff-v1',
        'package_sha256':config['package_sha256'],'host_commit':config.get('code_commit'),
        'paid_gate':'requires_exact_zip_smoke','validation_source':'official_development_validation',
        'state_file':'rounds.json','table':'round-table.json','no_automatic_upload_retry':True,
        'next_rounds':{cid:next_round(h) for cid,h in book['cases'].items()}})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['run','bundle','upload-receipt','feedback','report'])
    parser.add_argument('run',type=pathlib.Path);parser.add_argument('--native',type=pathlib.Path)
    parser.add_argument('--round',type=int,choices=[1,2,3]);parser.add_argument('--receipt',type=pathlib.Path)
    args=parser.parse_args();cfg=read(args.run/'run-config.json')
    if args.action=='run':run_batch(args.run,args.native,cfg['case_ids'],args.round)
    elif args.action=='bundle':print(json.dumps(bundle(args.run,args.round)))
    elif args.action=='upload-receipt':record_upload(args.run,args.round,args.receipt)
    elif args.action=='feedback':record_feedback(args.run,args.receipt)
    else:report(args.run,cfg,state(args.run,cfg))


if __name__=='__main__':main()
