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
            invalidated=len(self.findings)
            self.history.append({'candidate_hash':candidate,'edit':receipt});self.findings.clear()
            for item in self.knowledge:item['applicability_status']='recheck_after_edit'
            bound=self.feedback.get('candidate_hash')
            excerpt=self.feedback.get('excerpt')
            scope=self.feedback.get('evidence_scope') or ('unbound' if not bound else
                'current_candidate' if bound==candidate else 'other_candidate')
            return {'candidate_hash':candidate,'current_build_status':self.current(candidate)['current_build_status'],
                    'latest_feedback':{'candidate_hash':bound,'status':self.feedback.get('status','unverified'),
                        'evidence_scope':scope,'validator':self.feedback.get('validator'),
                        'log_sha256':self.feedback.get('log_sha256') or (excerpt.get('sha256') if isinstance(excerpt,dict) else None)},
                    'findings_invalidated':bool(invalidated),'findings_invalidated_count':invalidated,
                    'knowledge_reference_count':len(self.knowledge),
                    'knowledge_applicability_recheck_required':any(k.get('applicability_status')=='recheck_after_edit' for k in self.knowledge),
                    'guidance':'Prior logs and references can guide repair; they do not establish a different candidate build result. Recheck applicability as needed.'}
    def update_feedback(self,feedback,candidate):
        if feedback.get('candidate_hash')!=candidate:raise ValueError('stale_feedback')
        if feedback.get('status') not in ('success','build_failed','timeout','environment_error','unverified'):raise ValueError('invalid_build_status')
        if feedback['status']=='success' and not feedback.get('artifacts'):raise ValueError('success_requires_artifacts')
        if self.feedback:self.history.append({'feedback':self.feedback})
        self.feedback=feedback
    def current(self,candidate):
        return {'feedback':self.feedback,'history':self.history,'findings':self.findings,'knowledge':self.knowledge,
                'candidate_hash':candidate,'current_build_status':self.feedback.get('status','unverified') if self.feedback.get('candidate_hash')==candidate else 'unverified'}
