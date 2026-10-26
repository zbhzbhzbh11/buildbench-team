from dataclasses import dataclass, field
import copy
from .knowledge import SLOT_CHARS, size
@dataclass
class EvidenceState:
    feedback:dict
    history:list=field(default_factory=list)
    findings:dict=field(default_factory=dict)
    knowledge:list=field(default_factory=list)
    def add_knowledge(self,matches,candidate):
        incoming=[];seen=set()
        for match in matches:
            if match['id'] in seen:continue
            seen.add(match['id'])
            incoming.append({**copy.deepcopy(match),'candidate_hash_at_retrieval':candidate,
                             'applicability_status':'unassessed_reference_only'})
        self.knowledge=incoming+[item for item in self.knowledge if item['id'] not in seen]
        while self.knowledge and size(self.knowledge)>SLOT_CHARS:self.knowledge.pop()
    def edited(self,receipt,candidate):
        if receipt.get('changed'):
            self.history.append({'candidate_hash':candidate,'edit':receipt});self.findings.clear()
            for item in self.knowledge:item['applicability_status']='recheck_after_edit'
    def update_feedback(self,feedback,candidate):
        if feedback.get('candidate_hash')!=candidate:raise ValueError('stale_feedback')
        if feedback.get('status') not in ('success','build_failed','timeout','environment_error','unverified'):raise ValueError('invalid_build_status')
        if feedback['status']=='success' and not feedback.get('artifacts'):raise ValueError('success_requires_artifacts')
        if self.feedback:self.history.append({'feedback':self.feedback})
        self.feedback=feedback
    def current(self,candidate):
        return {'feedback':self.feedback,'history':self.history,'findings':self.findings,'knowledge':self.knowledge,
                'candidate_hash':candidate,'current_build_status':self.feedback.get('status','unverified') if self.feedback.get('candidate_hash')==candidate else 'unverified'}
