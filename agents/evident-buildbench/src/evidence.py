from dataclasses import dataclass, field
@dataclass
class EvidenceState:
    feedback:dict
    history:list=field(default_factory=list)
    findings:dict=field(default_factory=dict)
    knowledge:list=field(default_factory=list)
    feedback_by_environment:dict=field(default_factory=dict)
    def __post_init__(self):
        if self.feedback:self.feedback_by_environment[self.environment_key(self.feedback)]=self.feedback
    @staticmethod
    def environment_key(feedback):return feedback.get('environment_hash') or 'unknown:'+feedback.get('validator','unspecified')
    def edited(self,receipt,candidate):
        if receipt.get('changed'):
            self.history.append({'candidate_hash':candidate,'edit':receipt});self.findings.clear()
    def update_feedback(self,feedback,candidate):
        if feedback.get('candidate_hash')!=candidate:raise ValueError('stale_feedback')
        if feedback.get('status') not in ('success','build_failed','functional_check_failed','timeout','environment_error','unverified','source_export_failed','review_rejected','review_required','invalid_artifacts'):raise ValueError('invalid_build_status')
        if feedback['status']=='success' and not feedback.get('artifacts'):raise ValueError('success_requires_artifacts')
        if feedback['status']=='success' and feedback.get('validator')=='final_source_locked_local':
            export=feedback.get('source_export',{})
            if export.get('status')!='verified' or not feedback.get('submitted_tree_sha256') or export.get('dsc_sha256')!=feedback.get('submitted_dsc_sha256'):
                raise ValueError('success_requires_final_source_identity')
        if self.feedback:self.history.append({'feedback':self.feedback})
        self.feedback=feedback
        self.feedback_by_environment[self.environment_key(feedback)]=feedback
    def current(self,candidate,environment_hash=None):
        feedback=self.feedback if environment_hash is None else self.feedback_by_environment.get(environment_hash,{})
        return {'feedback':feedback,'feedback_by_environment':self.feedback_by_environment,'history':self.history,'findings':self.findings,'knowledge':self.knowledge,
                'candidate_hash':candidate,'environment_hash':environment_hash,'current_build_status':feedback.get('status','unverified') if feedback.get('candidate_hash')==candidate else 'unverified'}
