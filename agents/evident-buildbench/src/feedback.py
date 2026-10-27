"""Competition has no local Docker capability. The host may supply a backend."""
import json,os,pathlib,time,uuid,math


def save_message(path,value):
    path=pathlib.Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8')
    os.replace(temp,path)


class FeedbackProxy:
    """Only request validation of the current candidate; never run a builder."""
    round_managed=True
    def __init__(self,root,case_id):
        self.root=pathlib.Path(root);self.case_id=case_id;self.round=0;self.parent=os.getppid()

    def checked(self,path,candidate):
        if path.is_symlink():raise ValueError('feedback_symlink')
        data=json.loads(path.read_text(encoding='utf-8'))
        if data.get('case_id')!=self.case_id or data.get('candidate_hash')!=candidate:raise ValueError('stale_feedback')
        log=pathlib.Path(data.get('log_path',''))
        if log.is_symlink() or not log.is_file() or not log.resolve().is_relative_to(self.root.resolve()):raise ValueError('invalid_feedback_log')
        return data

    def initial_feedback(self,candidate):return self.checked(self.root/'initial.json',candidate)

    def __call__(self,candidate):
        if not 1<=self.round<=3:raise ValueError('invalid_feedback_round')
        request=self.root/'requests'/f'{self.round:03d}.json'
        if request.exists():raise ValueError('preserve_existing_feedback_request')
        save_message(request,{'case_id':self.case_id,'round':self.round,'candidate_hash':candidate})
        response=self.root/'responses'/f'{self.round:03d}.json'
        while not response.exists():
            if os.getppid()!=self.parent:raise RuntimeError('feedback_host_exited')
            time.sleep(.025)
        return self.checked(response,candidate)
def unavailable(candidate):
    return {'candidate_hash':candidate,'validator':'none','status':'unverified','exit_code':None,'log_path':None,'artifacts':[]}


def checked_capabilities(value,case_id):
    """Only a bound, understood local-host declaration can enable export guidance."""
    unknown={'schema_version':1,'case_id':case_id,'source_difference_export':{'status':'unknown'},
             'reason':'host_capability_missing_or_invalid'}
    if not isinstance(value,dict):return unknown
    export=value.get('source_difference_export')
    if (type(value.get('schema_version')) is not int or value['schema_version']!=1 or
        value.get('case_id')!=case_id or value.get('provider')!='official-feedback-v2' or
        value.get('source_root')!='.' or not isinstance(export,dict) or
        export.get('status') not in ('available','unknown','unavailable')):return unknown
    if export['status']=='available' and (
        value.get('source_format')!='3.0 (quilt)' or export.get('method')!='dpkg-source --auto-commit' or
        export.get('scope')!='export_copy' or export.get('old_patch_repair') is not False or
        value.get('old_quilt_patch_body_edit')!='protected' or
        value.get('patch_metadata_edit')!='allowed_with_body_unchanged' or
        value.get('manual_quilt_refresh')!='unavailable'):return unknown
    # Copy the declaration: a caller mutating config later cannot enable a capability.
    return json.loads(json.dumps(value))


class FeedbackProxyV2(FeedbackProxy):
    protocol='agent-feedback-v2'
    def __init__(self,root,case_id,budget,config):
        super().__init__(root,case_id);self.budget=budget;self.config=config
        self.host_capabilities=checked_capabilities(config.get('host_capabilities'),case_id)

    def request(self,candidate,round_number,operation='validate',arguments=None):
        if not 1<=round_number<=3 or operation not in ('validate','review','dependencies','diagnostics'):
            raise ValueError('invalid_feedback_request')
        identifier=uuid.uuid4().hex
        remaining=self.budget.remaining()
        packet={'protocol':self.protocol,'case_id':self.case_id,'round':round_number,
                'validation_id':identifier,'candidate_hash':candidate,'operation':operation,
                'arguments':arguments or {},'remaining_seconds':remaining,
                'activity_deadline':time.monotonic()+remaining}
        request=self.root/'requests'/(identifier+'.json')
        response=self.root/'responses'/(identifier+'.json')
        phase=self.root/'events'/(identifier+'.json')
        save_message(request,packet);accounted=0.;phase_start=None
        deadline=time.monotonic()+self.budget.remaining()+float(self.config.get('build_timeout',0))+5
        def account():
            nonlocal accounted,phase_start
            if not phase.is_file():return
            if phase.is_symlink():raise ValueError('phase_symlink')
            event=json.loads(phase.read_text())
            if any(event.get(k)!=packet[k] for k in ('validation_id','case_id','round','candidate_hash')):
                raise ValueError('stale_phase_event')
            start,end=event['started'],event.get('ended',time.monotonic())
            if not all(isinstance(x,(int,float)) and math.isfinite(x) for x in (start,end)) or end<start:
                raise ValueError('invalid_build_phase_clock')
            if phase_start is not None and start!=phase_start:raise ValueError('changed_build_phase_start')
            phase_start=start
            elapsed=min(end,time.monotonic())-start
            if (elapsed<accounted and 'ended' not in event) or elapsed>float(self.config.get('build_timeout',0))+1:
                raise ValueError('invalid_build_phase_duration')
            # Publishing an atomic final event can lag its actual end time.
            # Replace provisional exclusion with exact host start/end elapsed.
            self.budget.reconcile_build_wait(elapsed-accounted);accounted=elapsed
        closing_deadline=None
        try:
            while not response.exists():
                account()
                if self.budget.remaining()<=0:
                    # Only receive/close an already submitted validation. This
                    # fixed cleanup allowance cannot dispatch a model or tool.
                    if phase_start is None and operation!='review':self.budget.check()
                    if closing_deadline is None:closing_deadline=time.monotonic()+2
                    if time.monotonic()>closing_deadline:raise RuntimeError('feedback_cleanup_unconfirmed')
                if time.monotonic()>deadline:raise TimeoutError('feedback_response_deadline')
                if os.getppid()!=self.parent:raise RuntimeError('feedback_host_exited')
                time.sleep(.025)
            account()
            if response.is_symlink():raise ValueError('feedback_symlink')
            data=json.loads(response.read_text())
            if any(data.get(k)!=packet[k] for k in ('protocol','case_id','round','validation_id','candidate_hash','operation')):
                raise ValueError('stale_feedback')
            result=data['result']
            if operation in ('validate','review'):
                if result.get('candidate_hash')!=candidate or result.get('case_id')!=self.case_id:raise ValueError('stale_feedback')
                log=pathlib.Path(result.get('log_path',''))
                if log.is_symlink() or not log.is_file() or not log.resolve().is_relative_to(self.root.resolve()):
                    raise ValueError('invalid_feedback_log')
            return result
        except BaseException as error:
            save_message(self.root/'abandoned'/(identifier+'.json'),{'validation_id':identifier,'round':round_number,
                         'candidate_hash':candidate,'operation':operation})
            # The host operates on isolated snapshots. Do not enter another
            # round until it has acknowledged cancellation, or stop the case.
            if not isinstance(error,(ValueError,RuntimeError)):
                end=time.monotonic()+2
                while not response.exists() and time.monotonic()<end and os.getppid()==self.parent:time.sleep(.025)
                if not response.exists():raise RuntimeError('feedback_cleanup_unconfirmed') from error
            if isinstance(error,ValueError):
                save_message(self.root/'protocol-error.json',{'type':type(error).__name__,'reason':str(error)[:160],
                                                           'validation_id':identifier,'round':round_number})
            raise
