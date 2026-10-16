from dataclasses import dataclass, field
@dataclass
class EvidenceState:
    feedback:dict
    history:list=field(default_factory=list)
    findings:dict=field(default_factory=dict)
    knowledge:list=field(default_factory=list)
    def edited(self,receipt,candidate):
        if receipt.get('changed'):
            self.history.append({'candidate_hash':candidate,'edit':receipt});self.findings.clear()
    def update_feedback(self,feedback,candidate):
        if feedback.get('candidate_hash')!=candidate:raise ValueError('stale_feedback')
        if feedback.get('status') not in ('success','build_failed','timeout','environment_error','unverified','source_export_failed','review_rejected','review_required','invalid_artifacts'):raise ValueError('invalid_build_status')
        if feedback['status']=='success' and not feedback.get('artifacts'):raise ValueError('success_requires_artifacts')
        if feedback['status']=='success' and feedback.get('validator')=='final_source_locked_local':
            export=feedback.get('source_export',{})
            if export.get('status')!='verified' or not feedback.get('submitted_tree_sha256') or export.get('dsc_sha256')!=feedback.get('submitted_dsc_sha256'):
                raise ValueError('success_requires_final_source_identity')
        if self.feedback:self.history.append({'feedback':self.feedback})
        self.feedback=feedback
    def current(self,candidate):
        return {'feedback':self.feedback,'history':self.history,'findings':self.findings,'knowledge':self.knowledge,
                'candidate_hash':candidate,'current_build_status':self.feedback.get('status','unverified') if self.feedback.get('candidate_hash')==candidate else 'unverified'}
