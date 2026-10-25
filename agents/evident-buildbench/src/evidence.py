from dataclasses import dataclass, field
@dataclass
class EvidenceState:
    feedback:dict
    history:list=field(default_factory=list)
    findings:dict=field(default_factory=dict)
    knowledge:list=field(default_factory=list)
    investigation:object=None
    def edited(self,receipt,candidate):
        if receipt.get('changed'):
            self.history.append({'candidate_hash':candidate,'edit':receipt});self.findings.clear()
    def update_feedback(self,feedback,candidate):
        if feedback.get('candidate_hash')!=candidate:raise ValueError('stale_feedback')
        if feedback.get('status') not in ('success','build_failed','timeout','environment_error','unverified','candidate_rejected'):raise ValueError('invalid_build_status')
        if feedback['status']=='success' and not feedback.get('artifacts'):raise ValueError('success_requires_artifacts')
        if self.feedback==feedback:return
        if self.feedback:self.history.append({'feedback':self.feedback})
        self.feedback=feedback
    def current(self,candidate):
        return {'feedback':self.feedback,'history':self.history,'findings':self.findings,'knowledge':self.knowledge,
                'investigation':self.investigation.summary() if self.investigation else None,
                'candidate_hash':candidate,'current_build_status':self.feedback.get('status','unverified') if self.feedback.get('candidate_hash')==candidate else 'unverified'}
