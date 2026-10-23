"""Investigation tools attached to the existing controller, never another loop."""
import json,pathlib
from .investigation import Investigation
from .file_tools import tree_hash
from .repair_plan import validate_repair_record,reconcile_observations,record_transition
from .record_schema import parse_record,RecordArgumentsError

TOOL_PARAMETERS={'get_diagnostic_capabilities':{},'record_investigation':{'record_json':'string'},
    'record_repair':{'record_json':'string'},'update_hypothesis':{'event_json':'string'},
    'request_diagnostic':{'kind':'string','step_id':'string','question':'string'}}
class InvestigationTools:
    def init_investigation(self):
        self.state.investigation=Investigation(self.context.output,self.context.case_id,self.initial_hash)
        self.state.investigation.index_file(self.context.log,self.initial_hash,'build_log')
        self.investigation_record={};self.repair_records=[];self.previous_feedback={};self.observed_validations=set()
    def remaining_activity(self):return self.time_budget.remaining()
    def investigation_checkpoint(self,name,result):
        if self.context.mode!='development' or not isinstance(result,dict) or result.get('success') is False:return False
        if name in ('get_file_content_tool','search_files','get_structure_of_files','read_log','read_diagnostics'):
            self.state.investigation.read_action()
        return (self.remaining_activity()>180 and self.state.investigation.checkpoint()
                and self.state.investigation.correct(self.attempt))
    def investigation_finish(self,summary):
        checked={'allow':True,'reason':'ordinary_finish'}
        if (self.context.mode=='development' and not getattr(self,'forced_finish',False)
                and self.state.investigation.checkpoint()):
            checked=self.state.investigation.assess_finish(self.investigation_record,[],self.remaining_activity(),self.attempt)
        return {'success':True,'finish':True,'summary':summary,'investigation_stop':checked} if checked['allow'] else checked
    def valid_reference(self,ref):
        try:self.state.investigation.reference(ref);return True
        except (OSError,ValueError):return False
    def diagnostic_capabilities(self):
        if self.context.mode=='development':
            if hasattr(self.backend,'get_diagnostic_capabilities'):return self.backend.get_diagnostic_capabilities()
            if self.protocol=='agent-feedback-v2':return self.backend.request(tree_hash(self.context.repo),self.attempt,'diagnostic_capabilities')
        return {'status':'unsupported','kinds':[],'steps':[],'reason':'host_diagnostics_not_supported'}
    def investigation_dispatch(self,name,args):
        self.time_budget.check()
        if name=='get_diagnostic_capabilities':return self.diagnostic_capabilities()
        parsed_record=None
        try:
            if name in ('record_repair','record_investigation','update_hypothesis'):
                parsed_record=parse_record(args['event_json' if name=='update_hypothesis' else 'record_json'],name)
            if name=='record_investigation':
                record=parsed_record
                if record.get('issue_id')!=self.state.investigation.issue_id:
                    raise ValueError('issue_identity_mismatch')
                for hypothesis in record.get('hypotheses',[]):
                    h=hypothesis.get('hypothesis_id')
                    if h: self.state.investigation.hypothesis(h)
                # Validate late relation references before writing any observations.
                self.state.investigation.validate_progress(record)
                analysis=record.get('feedback_analysis')
                if analysis:
                    current=self.state.feedback
                    if analysis.get('candidate_hash')!=current.get('candidate_hash') or analysis.get('validation_id')!=current.get('validation_id'):
                        raise ValueError('feedback_analysis_identity_mismatch')
                    def current_ref(ref):
                        return self.valid_reference(ref) and self.state.investigation.reference(ref)['candidate_hash']==current.get('candidate_hash')
                    observed={**current,'observations':analysis.get('observations',{})}
                    for repair in self.repair_records:
                        if repair.get('candidate_hash')==current.get('candidate_hash'):
                            results=dict(repair_id=repair['repair_id'],validation_id=current.get('validation_id'),
                                interpretation='model_evidence_linked',observation_results=reconcile_observations(repair,observed,current_ref))
                            self.state.investigation.remember('observation_results',results)
                            self.state.investigation.append('repair-history.jsonl',results)
                    transition=record_transition(self.previous_feedback,
                        {**current,**{k:analysis[k] for k in ('stage','signature','object') if k in analysis}},
                        analysis.get('transition_checks',{}),current_ref)
                    self.state.history.append({'failure_transition':transition,'interpretation':'model_evidence_linked'})
                    self.state.feedback['failure_analysis']={**{k:current.get(k) for k in ('candidate_hash','validation_id','status')},
                        **{k:analysis[k] for k in ('stage','signature','object') if k in analysis},
                        'interpretation':'model_evidence_linked'}
                r=self.state.investigation.record_progress(record);self.investigation_record=record
            elif name=='update_hypothesis':r=self.state.investigation.update_hypothesis(parsed_record)
            elif name=='record_repair':
                record=parsed_record
                record['candidate_hash']=tree_hash(self.context.repo)
                record.setdefault('repair_id','repair-'+str(len(self.repair_records)+1))
                record['issue_id']=self.state.investigation.issue_id
                hypothesis=record.get('hypothesis')
                if isinstance(hypothesis,str) and hypothesis:
                    h=self.state.investigation.create_hypothesis(hypothesis,record.get('evidence_refs',[]))
                    record['hypothesis']=self.state.investigation.hypothesis(h)
                elif isinstance(hypothesis,dict) and hypothesis:
                    current=self.state.investigation.hypothesis(hypothesis['hypothesis_id'])
                    if hypothesis.get('revision',current['revision'])!=current['revision']:raise ValueError('revision_conflict')
                    record['hypothesis']=current
                r={'disposition':'advise','issues':validate_repair_record(record,self.valid_reference)}
                # Snapshot the declaration; later results are separate append-only events.
                self.repair_records.append(record)
                self.state.investigation.remember('repairs',record)
                self.state.investigation.append('repair-history.jsonl',record)
            elif name=='request_diagnostic':
                if self.context.mode!='development':
                    r={'status':'unsupported','reason':'host_diagnostics_not_supported','real_diagnostic_runs':0}
                elif hasattr(self.backend,'request_diagnostic'):r=self.backend.request_diagnostic(args,self.remaining_activity())
                elif self.protocol=='agent-feedback-v2':r=self.backend.request(tree_hash(self.context.repo),self.attempt,'request_diagnostic',args)
                else:r={'status':'unsupported','reason':'host_diagnostics_not_supported','real_diagnostic_runs':0}
                if r.get('log_path') and pathlib.Path(r['log_path']).is_file():
                    r['evidence_id']=self.state.investigation.index_file(r['log_path'],r.get('candidate_hash',self.initial_hash),'diagnostic_log')

            return r
        except RecordArgumentsError as e:
            return {'success':False,'error':'invalid_record_arguments','field':e.field,'expected':e.expected,
                    'hint':'Correct this field within the remaining budget; no record was saved.'}
    def before_validation(self,candidate):
        self.previous_feedback=dict(self.state.feedback.get('failure_analysis',self.state.feedback))
    def after_validation(self,feedback,candidate):
        from .investigation import identity
        event=feedback.get('validation_id') or identity(feedback)
        if event in self.observed_validations:return
        self.observed_validations.add(event)
        if self.repair_records and self.repair_records[-1].get('candidate_hash')!=candidate:
            record=json.loads(json.dumps(self.repair_records[-1]))
            record.update(candidate_hash=candidate,submission_id=event)
            self.repair_records.append(record);self.state.investigation.remember('repairs',record)
        log=feedback.get('log_path')
        if log and pathlib.Path(log).is_file():self.state.investigation.index_file(log,candidate,'build_log')
        self.state.history.append({'failure_transition':record_transition(self.previous_feedback,feedback,feedback.get('transition_checks',{}),self.valid_reference)})
        seen=set()
        for record in reversed(self.repair_records):
            if record.get('candidate_hash')==candidate and record['repair_id'] not in seen:
                seen.add(record['repair_id'])
                result=dict(repair_id=record['repair_id'],validation_id=event,observation_results=reconcile_observations(record,feedback,self.valid_reference))
                self.state.investigation.append('repair-history.jsonl',result);self.state.investigation.remember('observation_results',result)
