"""Bounded repair checkpoints; provenance and progress are not semantic proof."""
from copy import deepcopy
import json
from .common import AgentError, digest, json_bytes
from .tool_registry import READ_ONLY


def canonical_target(target):
    name=target.get('tool',target.get('action'))
    fields={'list_files':{'prefix':'','offset':0,'limit':200},
            'read_file':{'path':None,'offset':0,'limit':8192},
            'read_log_window':{'start':None,'count':40},
            'search_text':{'query':None,'pattern':'*'},
            'search_knowledge':{'query':None,'stage':None,'limit':3}}
    return {'tool':name,**{key:target.get(key,default) for key,default in fields.get(name,{}).items()}}


def validate_workflow(data):
    """The same bounded schema is used by native tools and internal callers."""
    from .providers import _validate
    from .tool_registry import diagnosis_schema
    try:
        _validate(data, diagnosis_schema())
    except ValueError:
        raise AgentError('invalid_structured_diagnosis') from None
    gaps=data.get('gaps',[])
    if len({x['id'] for x in gaps})!=len(gaps):
        raise AgentError('duplicate_gap_id')
    for item in gaps:
        target=item['target']
        name=target['tool']
        required={'list_files':None,'read_file':'path','search_text':'query','read_log_window':'start','search_knowledge':'query'}[name]
        if required and (required not in target or (isinstance(target[required],str) and not target[required].strip())):
            raise AgentError('gap_target_not_locatable')
        if item['status'] in ('answered','contradicted','unavailable') and not item.get('resolution','').strip():
            raise AgentError('gap_resolution_required')
    if data.get('next_action')=='fill_gap' and not any(x['status'] in ('open','still_open') for x in gaps):
        raise AgentError('fill_gap_requires_open_question')
    if data.get('next_action')=='candidate' and not data.get('candidate_plan'):
        raise AgentError('candidate_plan_required')
    if data.get('candidate_plan'):
        plan=data['candidate_plan']
        if any(not plan[k].strip() for k in ('behavior_change','expected_effect','risks')):
            raise AgentError('candidate_mechanism_effect_and_risk_required')


class RepairWorkflow:
    def __init__(self,checkpoint_rounds=2,convergence_fraction=.35):
        if type(checkpoint_rounds) is not int or not 1<=checkpoint_rounds<=30 or not .1<=convergence_fraction<=.8:
            raise AgentError('invalid_workflow_configuration')
        self.checkpoint_rounds=checkpoint_rounds
        self.convergence_fraction=convergence_fraction
        self.phase='locate'
        self.reason='Locate the stopping error and directly relevant current source.'
        self.gaps=[]
        self.plan=None
        self.candidate_state='none'
        self.active_diagnosis=None
        self.active_diagnosis_effective=False
        self.discovery_checkpoint_used=False
        self.read_rounds=0
        self.reads_since_diagnosis=0
        self.ignored_checkpoints=0
        self.without_convergence=0
        self.repeat_count=self.rehydration_count=0
        self.signatures=set()
        self.gap_observations={}
        self.pending_recovery=set()
        self.edit_failures={}
        self.evidence_failures={}
        self.first_source_observed=False
        self.first_source_hint=None
        self.round_progress=0
        self.transitions=[]
        self.first_effective_diagnosis=self.first_candidate_plan=None
        self.first_apply_attempt=self.first_applied=None

    def transition(self,phase,reason,attempt=None):
        if self.phase!=phase or self.reason!=reason:
            self.transitions.append({'attempt':attempt,'from':self.phase,'to':phase,'reason':reason})
        self.phase,self.reason=phase,reason

    def before_request(self,context,budget,remaining_calls):
        if self.active_diagnosis and context.diagnosis.get('status')=='stale_after_source_change':
            self.active_diagnosis=None
            self.active_diagnosis_effective=False
            if self.candidate_state not in ('applied','unverified'):
                self.plan=None
                self.candidate_state='rejected'
        pressure=(budget['known_actual_tokens']>=budget['token_limit']*self.convergence_fraction
                  or remaining_calls is not None and remaining_calls<=3)
        if remaining_calls is not None and remaining_calls<=1:
            self.transition('finalize','Only the final request remains: send finish alone with the candidate state and explicit limitations; target validation remains unverified.')
        elif context.candidate.get('modified_paths'):
            self.transition('check','Candidate applied; make only necessary consistency reads or finish unverified.')
        elif self.plan and self.active_diagnosis:
            self.transition('candidate','A version-bound proposal exists; apply it or state the specific blocking fact.')
        elif self.active_diagnosis and any(g['status'] in ('open','still_open') for g in self.gaps) and self.reads_since_diagnosis<2:
            self.transition('fill_gap','Answer an active discriminator and update the judgment before further exploration.')
        elif self.read_rounds>=self.checkpoint_rounds or pressure:
            self.transition('diagnose','Record current hypothesis, observed citations, specific gaps and next_action; no forced patch.')
        self.first_source_hint=self.first_source_execution(context)
        context.workflow=self.state()
        return self.state()

    def reject_evidence(self,code,decision,context):
        """Bound one actual target/problem; recovery facts never echo refused prose."""
        from .diagnosis_contract import diagnosis_refusal
        key=digest(json_bytes({'problem':code,'target':canonical_target(decision)}))
        attempts=min(3,self.evidence_failures.get(key,{}).get('attempts',0)+1)
        self.evidence_failures[key]={'problem_code':code,'attempts':attempts,
            'remaining_corrections':max(0,2-attempts)}
        facts=diagnosis_refusal(code)
        state=self.state()
        registered=[{'gap_id':g['id'],'target':canonical_target(g['target'])}
                    for g in self.gaps if g['status'] in ('open','still_open')]
        read_targets=self.known_first_source_targets(context)
        first_source=self.first_source_execution(context)
        if self.phase=='finalize':
            advice='Send finish alone with the current candidate state and explicit limitations; target validation remains unverified.'
        elif getattr(context,'candidate',{}).get('modified_paths'):
            advice='Send finish alone for the applied unverified candidate, or make only a necessary current-source consistency check while requests remain.'
        elif self.plan and self.active_diagnosis and not registered:
            advice='A current candidate plan already exists with no open gaps. Send apply_edits alone using its observed original text and hash, or finish with the limitation.'
        elif registered:
            advice='Use a registered open gap_id and its exact target from evidence_recovery. After two targeted read rounds send record_diagnosis alone with observed citations, or finish.'
        else:
            advice='Send record_diagnosis alone with observed citations and the essential question, or declare a matching essential evidence.new_gap within the existing read window; finish remains available.'
        if code in ('first_source_evidence_required','candidate_edit_or_finish_required'):
            facts.update(error_code=code,field='action',rejection_category='precondition')
            if code=='first_source_evidence_required' and self.phase=='locate':
                advice='Read directly relevant current source from the observed path hints within the existing locate window, or record the specific missing fact or finish.'
        if first_source:
            advice='Send read_file alone with one exact target from evidence_recovery.first_source_execution, omitting evidence entirely. These are current discovered paths, not registered gap IDs. Then record a diagnosis with the observed source, or finish with the limitation.'
            state['expected_next_actions']=['read_file','record_diagnosis','finish']
        elif read_targets:
            advice+=' Known read targets are observed path hints, not registered gaps or source evidence; after the locate checkpoint use a matching registered gap or essential evidence.new_gap within the existing read window.'
        if attempts>=3:
            advice='The same evidence target/problem exhausted its corrections. '+advice
        facts.update(workflow_phase=self.phase,expected_next_actions=state['expected_next_actions'],
            suggested_next_action=advice,retryable=attempts<3,
            evidence_recovery={'registered_open_gaps':registered,'problem_code':code,
                'problem_attempts':attempts,'remaining_corrections':max(0,2-attempts),
                'known_read_targets':read_targets})
        if first_source:
            facts['evidence_recovery']['first_source_execution']=first_source
        error=AgentError(code)
        error.refusal=facts
        raise error

    def known_first_source_targets(self,context):
        if self.first_source_observed:
            return []  # Source version changes do not reopen first discovery.
        versions=getattr(context,'current_versions',{})
        if any(versions.get(path)==source.get('sha256')
               for path,source in getattr(context,'sources',{}).items()):
            return []  # Omitted current source remains observed; rehydration is not first discovery.
        paths=[path for path,item in getattr(context,'discovered_files',{}).items()
               if versions.get(path)==item.get('sha256')]
        registered={g['target'].get('path') for g in self.gaps
                    if g['status'] in ('open','still_open') and g['target']['tool']=='read_file'}
        logs='\n'.join(x.get('text','') for x in getattr(context,'initial',{}).get('failure_summary',{}).get('candidates',[]))
        ranking=getattr(context,'ranked_discovered_paths',None)
        if ranking:
            order={path:index for index,path in enumerate(ranking())}
            paths.sort(key=lambda path:order.get(path,len(order)))
        else:
            paths.sort(key=lambda path:(path not in registered,path.rsplit('/',1)[-1] not in logs,path))
        return [{'tool':'read_file','path':path,'offset':0,'limit':8192} for path in paths[:8]]

    def first_source_execution(self,context):
        """One exact current discovery read, without inventing a semantic gap.

        A successful source observation consumes this entry for the entire run.
        Accepted diagnoses and actual edit recovery retain their original windows.
        """
        if (self.phase not in ('locate','diagnose') or self.active_diagnosis or self.plan
                or self.pending_recovery or self.gaps
                or getattr(context,'candidate',{}).get('modified_paths')
                or getattr(context,'diagnosis',{}).get('status')=='stale_after_source_change'):
            return None
        targets=self.known_first_source_targets(context)
        if not targets:
            return None
        return {'action':'read_file','submit_alone':True,'targets':targets,
            'source_versions':{target['path']:context.current_versions[target['path']] for target in targets},
            'evidence_required':False,
            'rule':'Use one exact target without evidence. Discovered paths are not registered gap IDs or source citations. After this first source receipt record the current diagnosis or finish; existing evidence and recovery limits still apply.'}

    def request_action_scope(self,context):
        """Select the next request's tools from current facts; never authorize a write.

        The planner calls this again after rebuilding the exact model context.
        Omitted evidence, a new question or recovery keeps evidence tools available.
        The edit transaction still validates actual disk bytes and replacement text.
        """
        gap_scope=self._gap_action_scope(context)
        if gap_scope:
            return gap_scope
        if self.phase=='diagnose' and self.first_source_execution(context):
            return ('read_file','record_diagnosis','finish')
        checkpoint = self._diagnosis_checkpoint_scope(context)
        if checkpoint:
            return checkpoint
        if (self.phase=='check' and context.candidate.get('modified_paths')
                and not self.pending_recovery and not self.plan
                and not any(g['status'] in ('open','still_open') for g in self.gaps)):
            return ('read_file','record_diagnosis','apply_edits','finish')
        record=getattr(context,'diagnosis',{})
        if (self.phase!='candidate' or not self.plan or not self.active_diagnosis_effective
                or record.get('id')!=self.active_diagnosis
                or record.get('status')=='stale_after_source_change'
                or record.get('candidate_plan')!=self.plan
                or self.pending_recovery or context.candidate.get('modified_paths')
                or any(g['status'] in ('open','still_open') for g in self.gaps)):
            return None
        if any(context.current_versions.get(path)!=version
               for path,version in record.get('source_versions',{}).items()):
            return None
        from .policy_guard import editable
        try:
            context.require_visible_diagnosis(record)
            replacements=[]
            for change in self.plan['changes']:
                path,kind=change['path'],change.get('kind','edit')
                editable(path,context.initial.get('allowed_prefix',''))
                if kind=='create':
                    if path in context.current_versions:
                        return None
                else:
                    if context.current_versions.get(path)!=change.get('sha256'):
                        return None
                    replacements.append({'kind':kind,'path':path,
                        'expected_sha256':change['sha256'],'old_text':change.get('old_text')})
            context.require_visible_edit(replacements)
        except AgentError:
            return None
        return ('apply_edits','record_diagnosis','finish')

    def _diagnosis_checkpoint_scope(self,context):
        """An observed checkpoint asks for judgment, not unrelated exploration."""
        if (self.phase!='diagnose' or not context.sources or self.pending_recovery
                or self.plan or context.candidate.get('modified_paths')
                or context.diagnosis.get('status')=='stale_after_source_change'
                or any(g['status'] in ('open','still_open') for g in self.gaps)
                or not context._cited_log_lines().issubset(context.visible_log_lines)):
            return None
        from .context_manager import merged
        needs_source = False
        for path,state in context.sources.items():
            if context.current_versions.get(path)!=state['sha256']:
                return None
            visible=merged([[part['offset'],part['end_offset']] for part in context.visible.get(path,[])])
            observed=state['observed_ranges']
            if any(not any(a<=start and b>=end for a,b in visible) for start,end in observed):
                needs_source=True
            total=state.get('total')
            if type(total) is not int or not any(a==0 and b==total for a,b in merged(observed)):
                needs_source=True
        if needs_source:
            return ('read_file','record_diagnosis','apply_edits','finish')
        return ('record_diagnosis','apply_edits','finish')

    def _gap_action_scope(self,context):
        """Expose accepted discriminator tools without authorizing their targets.

        Read windows and exact gap bindings remain checked independently by guard.
        Omitted target text is why a gap may need a read, not stale source proof.
        """
        record=getattr(context,'diagnosis',{})
        if (self.phase not in ('fill_gap','diagnose','candidate')
                or not self.active_diagnosis or not self.active_diagnosis_effective
                or record.get('id')!=self.active_diagnosis
                or record.get('status')=='stale_after_source_change'
                or not record.get('log_lines') or not record.get('source_versions')
                or self.pending_recovery or context.candidate.get('modified_paths')
                or any(context.current_versions.get(path)!=version
                    for path,version in record['source_versions'].items())):
            return None
        targets={gap['target']['tool'] for gap in self.gaps if gap['status'] in ('open','still_open')}
        if not targets or not targets.issubset(READ_ONLY):
            return None
        if self.reads_since_diagnosis>=2:
            return ('record_diagnosis','apply_edits','finish')
        if self._gap_judgment_ready(context):
            return ('record_diagnosis','apply_edits','finish')
        from .tool_registry import specs
        return tuple(tool['name'] for tool in specs()
                     if tool['name'] in targets|{'record_diagnosis','finish'})

    def _gap_judgment_ready(self,context):
        """A real novel discriminator permits judgment, never answers it for the model."""
        active=[gap for gap in self.gaps if gap['status'] in ('open','still_open')]
        if (not active or self.pending_recovery
                or any(state.get('transaction_rejection') for state in self.edit_failures.values())):
            return False
        novel=False
        for gap in active:
            target=canonical_target(gap['target'])
            observation=self.gap_observations.get(gap['id'],{})
            path=target.get('path')
            source=context.sources.get(path,{})
            receipt_hash=observation.get('receipt_sha256')
            if (target['tool']!='read_file' or observation.get('tool')!='read_file'
                    or observation.get('target')!=target or observation.get('path')!=path
                    or observation.get('sha256')!=source.get('sha256')
                    or context.current_versions.get(path)!=source.get('sha256')
                    or not isinstance(receipt_hash,str) or len(receipt_hash)!=64
                    or any(char not in '0123456789abcdef' for char in receipt_hash)
                    or any(context.current_versions.get(p)!=version
                        for p,version in observation.get('source_versions',{}).items())
                    or not self.redundant_candidate_read(gap['target'],context)):
                return False
            novel=novel or observation.get('new_evidence') is True
        if not novel:
            return False
        try:
            context.require_visible_diagnosis(context.diagnosis)
        except AgentError:
            return False
        from .context_manager import merged
        for citation in context.diagnosis.get('source_evidence',[]):
            path=citation['path']
            source=context.sources.get(path,{})
            ranges=([[citation['offset'],citation['end_offset']]]
                if 'offset' in citation and 'end_offset' in citation else source.get('observed_ranges',[]))
            visible=merged([[piece['offset'],piece['end_offset']] for piece in context.visible.get(path,[])])
            if not ranges or any(not any(a<=start and b>=end for a,b in visible) for start,end in ranges):
                return False
        return True

    def request_action_scope_reason(self,context):
        """Same tool tuples can serve first discovery or an accepted question."""
        if self._gap_action_scope(context):
            return ('gap_judgment_required' if self.reads_since_diagnosis>=2 else
                'gap_judgment_ready' if self._gap_judgment_ready(context) else 'gap_evidence')
        if self.phase=='diagnose' and self.first_source_execution(context):
            return 'first_source_execution'
        checkpoint=self._diagnosis_checkpoint_scope(context)
        if checkpoint:
            return 'source_completion' if 'read_file' in checkpoint else 'diagnosis_checkpoint'
        if self.phase=='check' and self.request_action_scope(context):
            return 'candidate_check'
        return 'candidate_execution' if self.request_action_scope(context) else None

    def omitted_observed_source_read(self,decision,context):
        """One current observed range may need rehydration after compression.

        A never-read tail, a changed hash, or a supplied illegal gap ID cannot
        use this route. Existing pending recovery and gap rules remain separate.
        """
        if (decision.get('action')!='read_file' or decision.get('evidence')
                or any(g['status'] in ('open','still_open') for g in self.gaps)):
            return False
        target=canonical_target(decision)
        source=context.sources.get(target['path'],{})
        start,limit,total=target['offset'],target['limit'],source.get('total')
        if (type(start) is not int or type(limit) is not int or start<0 or not 1<=limit<=65536
                or context.current_versions.get(target['path'])!=source.get('sha256')):
            return False
        end=min(start+limit,total) if type(total) is int else start+limit
        if start>=end or not any(a<=start and b>=end for a,b in source.get('observed_ranges',[])):
            return False
        from .context_manager import merged
        visible=merged([[part['offset'],part['end_offset']] for part in context.visible.get(target['path'],[])])
        return not any(a<=start and b>=end for a,b in visible)

    def redundant_candidate_read(self,decision,context):
        """Recognize only already observed, currently visible exact read ranges."""
        target=canonical_target(decision)
        if target['tool']=='read_file':
            start,limit=target['offset'],target['limit']
            source=context.sources.get(target['path'],{})
            total=source.get('total')
            if (type(start) is not int or type(limit) is not int or start<0
                    or not 1<=limit<=65536 or type(total) is not int
                    or context.current_versions.get(target['path'])!=source.get('sha256')):
                return False
            end=min(start+limit,total)
            from .context_manager import merged
            visible=merged([[x['offset'],x['end_offset']]
                for x in context.visible.get(target['path'],[])])
            return (start<end and any(a<=start and b>=end for a,b in source.get('observed_ranges',[]))
                and any(a<=start and b>=end for a,b in visible))
        if target['tool']=='read_log_window':
            start,count=target['start'],target['count']
            total=context.initial.get('failure_summary',{}).get('total_lines')
            if type(start) is not int or type(count) is not int or start<1 or not 1<=count<=100:
                return False
            end=min(start+count,total+1) if type(total) is int else start+count
            return (start<end and set(range(start,end)).issubset(context.visible_log_lines)
                and any(a<=start and b>=end for a,b in context.log_ranges))
        return False

    def redundant_first_source_location(self,decision,context):
        if not self.known_first_source_targets(context):
            return False
        target=canonical_target(decision)
        if target['tool']=='list_files':
            offset,limit=target['offset'],target['limit']
            if type(offset) is not int or type(limit) is not int or offset<0 or not 1<=limit<=200:
                return False
            versions=getattr(context,'current_versions',{})
            paths=sorted(path for path in versions if path.startswith(target['prefix']))[offset:offset+limit]
            discovered=getattr(context,'discovered_files',{})
            return bool(paths) and all(discovered.get(path,{}).get('sha256')==versions[path] for path in paths)
        if target['tool']=='read_log_window':
            start,count=target['start'],target['count']
            if type(start) is not int or type(count) is not int or start<1 or not 1<=count<=100:
                return False
            total=getattr(context,'initial',{}).get('failure_summary',{}).get('total_lines')
            end=min(start+count,total+1) if type(total) is int else start+count
            return (start<end and set(range(start,end)).issubset(getattr(context,'visible_log_lines',set()))
                    and any(a<=start and b>=end for a,b in getattr(context,'log_ranges',[])))
        return False

    def guard(self,decision,context,rejection=None):
        name=decision['action']
        if name=='apply_edits':
            state=self.edit_failures.get(self.edit_key(decision),{})
            if state.get('attempts',0)>=4:
                raise AgentError('edit_recovery_budget_exhausted')
            if rejection and state.get('rejections',{}).get(self.rejection_key(rejection),0)>=2:
                raise AgentError('edit_correction_limit: repeated rejected problem; revise judgment or finish')
            # Pure diagnosis/source checks cannot prove a runtime transaction
            # obstacle has disappeared. Keep its own latch for this patch.
            transaction=state.get('transaction_rejection')
            if transaction and state.get('rejections',{}).get(transaction,0)>=2:
                raise AgentError('edit_correction_limit: repeated transaction failure; finish with the limitation')
        if name not in READ_ONLY:
            return None
        if self.phase=='locate':
            if self.redundant_first_source_location(decision,context):
                self.reject_evidence('first_source_evidence_required',decision,context)
            return None
        if name=='read_file' and decision.get('path') in self.pending_recovery:
            return 'Read only the current exact range needed to correct the rejected edit.'
        if self.phase=='check' and name=='read_file' and decision.get('path') in context.candidate.get('modified_paths',[]):
            return None
        if self.omitted_observed_source_read(decision,context):
            return 'Restore only this exact previously observed current range omitted by compression.'
        evidence=decision.get('evidence')
        if not evidence and self._gap_action_scope(context):
            self.reject_evidence('active_gap_required',decision,context)
        if evidence:
            selected=next((g for g in self.gaps if g['id']==evidence['gap_id']),None)
            if evidence.get('new_gap'):
                selected=deepcopy(evidence['new_gap'])
                if selected['id']!=evidence['gap_id']:
                    self.reject_evidence('gap_id_mismatch',decision,context)
                # Validate a new question without claiming it has already been answered.
                if selected['status']!='open':
                    self.reject_evidence('new_gap_must_be_open',decision,context)
                validate_workflow({'stage':'unknown','log_lines':[],'hypothesis':'Explicit new evidence question',
                    'supporting_evidence':[],'opposing_evidence':[],'missing_information':[],
                    'next_step':'Answer the discriminator','next_action':'fill_gap','gaps':[selected]})
                if len([g for g in self.gaps if g['status'] in ('open','still_open')])>=3:
                    self.reject_evidence('active_gap_limit',decision,context)
            if not selected or selected['status'] not in ('open','still_open'):
                self.reject_evidence('active_gap_required',decision,context)
            target=selected['target']
            actual=canonical_target(decision)
            if canonical_target(target)!=actual or any(actual.get(k)!=v
                                           for k,v in target.items() if k!='tool'):
                self.reject_evidence('evidence_action_does_not_match_gap_target',decision,context)
            if self.reads_since_diagnosis>=2 and self.active_diagnosis:
                self.reject_evidence('gap_evidence_requires_judgment_update',decision,context)
            if self.redundant_first_source_location(decision,context):
                self.reject_evidence('first_source_evidence_required',decision,context)
            if evidence.get('new_gap'):
                self.gaps=[g for g in self.gaps if g['status'] in ('open','still_open')]+[selected]
            return None
        first_source=self.first_source_execution(context)
        if first_source and name=='read_file':
            if canonical_target(decision) in first_source['targets']:
                return None
            self.reject_evidence('first_source_evidence_required',decision,context)
        if self.request_action_scope(context) and self.redundant_candidate_read(decision,context):
            self.reject_evidence('candidate_edit_or_finish_required',decision,context)
        if self.redundant_first_source_location(decision,context):
            self.reject_evidence('first_source_evidence_required',decision,context)
        if self.phase in ('diagnose','fill_gap','candidate'):
            self.ignored_checkpoints+=1
            if self.ignored_checkpoints>1:
                self.reject_evidence('diagnosis_checkpoint_required',decision,context)
            return 'Diagnosis checkpoint due: record current judgment next, or associate essential evidence with a specific gap.'
        return None

    def record(self,record,context):
        effective=bool(record.get('log_lines') and record.get('source_versions'))
        discovery=bool(record.get('log_lines') and record.get('next_action')=='fill_gap' and
                       any(g['status'] in ('open','still_open') for g in record.get('gaps',[])) and
                       not record.get('candidate_plan'))
        if not effective and not discovery:
            return
        # Deliberately exclude hypothesis prose, confidence and arbitrary IDs.
        # New cited versions, contrary observations, resolved questions and exact
        # proposal mechanisms are observable changes; equivalent restatements are not.
        from .context_manager import merged
        ranges={}
        whole_versions=set()
        for citation in record.get('source_evidence',[]):
            path=citation['path']
            ranges.setdefault(path,[])
            if citation.get('offset') is None and citation.get('end_offset') is None:
                whole_versions.add(path)
            else:
                ranges[path].append((citation['offset'],citation['end_offset']))
        source_ranges=[]
        for path,intervals in ranges.items():
            coverage=merged(intervals)
            source=getattr(context,'sources',{}).get(path,{})
            total=source.get('total') if source.get('sha256')==record.get('source_versions',{}).get(path) else None
            # This normalizes cited version facts only. It never supplies source
            # text, expands model visibility or authorizes an edit.
            if path in whole_versions or (total is not None and coverage==[[0,total]]):
                source_ranges.append((path,None,None))
            else:
                source_ranges.extend((path,start,end) for start,end in coverage)
        signature={'sources':record.get('source_versions',{}),'logs':sorted(set(record['log_lines'])),
            'source_ranges':sorted(source_ranges,key=json_bytes),
            # Planned targets have no observed facts. Changing their parameters,
            # IDs or wording cannot refresh the convergence clock.
            'resolved_gaps':sorted({json.dumps([canonical_target(g['target']),g['status']],sort_keys=True,
                                               ensure_ascii=False,separators=(',',':'))
                                    for g in record.get('gaps',[]) if g['status'] in ('answered','contradicted')}),
            'plan':[(x['path'],None if x.get('kind')=='create' else x.get('sha256'),
                     None if x.get('kind')=='create' else x.get('old_text'))
                    for x in record.get('candidate_plan',{}).get('changes',[])]}
        key=digest(json.dumps(signature,sort_keys=True,ensure_ascii=False).encode('utf-8'))
        new_evidence=effective and key not in self.signatures
        if new_evidence:
            self.signatures.add(key)
            self.round_progress+=1
        self.active_diagnosis=record['id']
        self.first_source_hint=None
        self.active_diagnosis_effective=effective
        self.gaps=deepcopy(record.get('gaps',[]))
        self.gap_observations={g['id']:self.gap_observations[g['id']] for g in self.gaps
            if self.gap_observations.get(g['id'],{}).get('target')==canonical_target(g['target'])}
        self.plan=deepcopy(record.get('candidate_plan'))
        # A log-only checkpoint can open one bounded source-discovery window.
        # New IDs, prose, questions or targets cannot keep refreshing it.
        if new_evidence or (not effective and discovery and not self.discovery_checkpoint_used):
            self.reads_since_diagnosis=0
            self.ignored_checkpoints=0
        if not effective:self.discovery_checkpoint_used=True
        if self.plan:
            self.candidate_state='proposed'
            self.transition('candidate','Structured candidate plan has current visible citations and original text.')
        elif record.get('next_action')=='finish':
            self.transition('finalize','The recorded decision is to finish with explicit limitations.')
        elif self.gaps:
            self.transition('fill_gap','A specific unresolved question needs targeted evidence.')
        else:
            self.transition('diagnose','Choose a typed next_action and specific gap or candidate plan.')

    def observe(self,decision,receipt,novelty,attempt,budget,context):
        name=decision['action']
        event={'attempt':attempt,'known_actual_tokens':budget['known_actual_tokens']}
        if name=='apply_edits' and self.first_apply_attempt is None:
            self.first_apply_attempt=deepcopy(event)
        if name=='apply_edits' and decision.get('edits'):
            key=self.edit_key(decision)
            state=self.edit_failures.setdefault(key,{'attempts':0,'rejections':{},'error':None})
            previous=state.get('last_rejection')
            rejection=receipt.get('rejection_identity') or (self.rejection_key(receipt) if not receipt.get('ok') else None)
            state['submissions']=state.get('submissions',0)+1
            state['attempts']=min(4,state['attempts']+1)
            state['remaining_corrections']=max(0,4-state['attempts'])
            state['previous_rejection_removed']=bool(previous and previous!=rejection and
                (receipt.get('ok') or previous!=state.get('transaction_rejection')))
            if rejection:
                state['rejections'][rejection]=state['rejections'].get(rejection,0)+1
                state['last_rejection']=rejection
                state['error']=receipt.get('error_code',receipt.get('reason',receipt.get('error','unknown')))
                if receipt.get('rejection_category')=='transaction':
                    state['transaction_rejection']=rejection
            elif receipt.get('ok'):
                state.pop('transaction_rejection',None)
            receipt['remaining_corrections']=state['remaining_corrections']
            receipt['recovery']={**receipt.get('recovery',{}),'previous_rejection':previous,'current_rejection':rejection,
                'previous_rejection_removed':state['previous_rejection_removed']}
            if state['remaining_corrections']==0:receipt['retryable']=False
        if not receipt.get('ok'):
            if name=='apply_edits':
                self.candidate_state='rejected'
                # Provider refusals and tagged pure judgment checks never
                # establish missing source or a transaction obstacle. Keep
                # earlier recovery; unknown/source/runtime failures stay guarded.
                if (receipt.get('failure_type')!='protocol'
                        and receipt.get('source_recovery_required') is not False):
                    self.pending_recovery.update(x['path'] for x in decision.get('edits',[]))
            return
        if name=='record_diagnosis' or (name=='apply_edits' and self.active_diagnosis):
            if self.active_diagnosis_effective and self.first_effective_diagnosis is None:
                self.first_effective_diagnosis=deepcopy(event)
            if self.plan and self.first_candidate_plan is None:
                self.first_candidate_plan=deepcopy(event)
        if name=='apply_edits' and receipt.get('modified_paths'):
            self.candidate_state='unverified'
            self.pending_recovery.clear()
            if self.plan and all(any(
                    edit['path']==change['path'] and edit['kind']==change.get('kind','edit')
                    and (edit['kind']=='create' or edit.get('expected_sha256')==change.get('sha256'))
                    and (edit['kind']!='edit' or edit.get('old_text')==change.get('old_text'))
                    for edit in decision.get('edits',[])) for change in self.plan['changes']):
                # Only exact fully submitted plans retire. Partial or narrower
                # edits leave the remaining plan and its recovery routes intact.
                self.plan=None
            self.round_progress+=1
            if self.first_applied is None:
                self.first_applied=deepcopy(event)
        if name in READ_ONLY:
            if name in ('read_file','search_text') and any(
                    context.current_versions.get(path)==source.get('sha256')
                    for path,source in context.sources.items()):
                self.first_source_observed=True
                self.first_source_hint=None
            if receipt.get('cached'):
                self.repeat_count+=1
            if receipt.get('rehydration'):
                self.rehydration_count+=1
            evidence=decision.get('evidence')
            selected=next((g for g in self.gaps if evidence and g['id']==evidence['gap_id']
                           and g['status'] in ('open','still_open')
                           and canonical_target(g['target'])==canonical_target(decision)),None)
            if selected:
                from .source_tools import search_paths
                target=canonical_target(decision)
                self.gap_observations[evidence['gap_id']]={'attempt':attempt,'tool':name,
                    'path':receipt.get('path'),'sha256':receipt.get('sha256'),'reason':evidence['reason'],
                    'log_range':[receipt.get('line_start'),receipt.get('line_end')],
                    'target':target,'receipt_sha256':digest(json_bytes(receipt)),
                    'source_versions':{p:context.current_versions[p] for p in
                                       search_paths(context.current_versions,target['pattern'])}
                                       if name=='search_text' else {},
                    'knowledge_sha256':receipt.get('knowledge_sha256'),
                    'new_evidence':any(novelty.values())}
                # Receipt is evidence, not an automatically answered semantic question.

    @staticmethod
    def rejection_key(receipt):
        facts={k:receipt.get(k) for k in ('error_code','field','rejection_category','condition_sha256')}
        for key in ('required_fields','allowed_values'):
            facts[key]=sorted(receipt.get(key) or [],key=json_bytes)
        return digest(json_bytes(facts))

    @staticmethod
    def edit_key(decision):
        fields={'edit':('expected_sha256','old_text','new_text'),
                'replace':('expected_sha256','content'),'create':('content',)}
        edits=[]
        for item in decision.get('edits',[]):
            value={k:item.get(k) for k in ('kind','path',*fields.get(item.get('kind'),()))}
            if item.get('kind')=='create':value['executable']=item.get('executable',False)
            edits.append(value)
        return digest(json_bytes(sorted(edits,key=lambda x:json.dumps(x,sort_keys=True))))

    def end_round(self,decisions,receipts,attempt):
        read_success=any(d['action'] in READ_ONLY and r.get('ok') for d,r in zip(decisions,receipts))
        if read_success:
            self.read_rounds+=1
            self.reads_since_diagnosis+=1
        meaningful=self.round_progress
        self.round_progress=0
        if meaningful:
            self.without_convergence=0
        elif self.read_rounds>=self.checkpoint_rounds or not read_success:
            self.without_convergence+=1
        if self.transitions and self.transitions[-1]['attempt'] is None:
            self.transitions[-1]['attempt']=attempt
        return meaningful

    def state(self):
        expected={'locate':['read_log_window','read_file','search_text'],
            'diagnose':['record_diagnosis','apply_edits with diagnosis','targeted evidence','finish'],
            'fill_gap':['targeted evidence','record_diagnosis','finish'],
            'candidate':['apply_edits','targeted evidence','finish'],
            'check':['read_file for consistency','apply_edits for related changes','finish'],
            'finalize':['finish']}[self.phase]
        if self.phase=='candidate' and not any(g['status'] in ('open','still_open') for g in self.gaps):
            expected=['apply_edits','finish']
        state={'workflow_phase':self.phase,'checkpoint_reason':self.reason,
            'active_hypothesis_id':self.active_diagnosis,'open_gap_ids':[g['id'] for g in self.gaps if g['status'] in ('open','still_open')],
            'gaps':self.gaps,'candidate_plan':self.plan,'candidate_state':self.candidate_state,
            'expected_next_actions':expected,'read_only_rounds':self.read_rounds,
            'consecutive_without_reasoning_progress':self.without_convergence,
            'duplicate_reads':self.repeat_count,'rehydration_reads':self.rehydration_count,
            'gap_observations':self.gap_observations,'edit_failures':self.edit_failures,
            'pending_recovery':sorted(self.pending_recovery),
            'evidence_failures':self.evidence_failures,
            'first_effective_diagnosis':self.first_effective_diagnosis,'first_candidate_plan':self.first_candidate_plan,
            'first_apply_attempt':self.first_apply_attempt,'first_applied':self.first_applied,
            'transitions':self.transitions[-30:]}
        if self.first_source_hint and self.phase in ('locate','diagnose'):
            state['first_source_execution']=self.first_source_hint
            if self.phase=='diagnose':
                state['expected_next_actions']=['read_file','record_diagnosis','finish']
        if self.phase=='candidate' and self.plan and self.active_diagnosis_effective:
            changes=self.plan['changes']
            state['candidate_execution']={'action':'apply_edits','submit_alone':True,
                'alternative_actions':['record_diagnosis','finish'],
                'field_mapping':{'path':'path','sha256':'expected_sha256',
                    'old_text':'old_text','mechanism':'reason'},
                'changes':[{'kind':x.get('kind','edit'),'path':x['path']} for x in changes[:8]],
                'omitted_changes':max(0,len(changes)-8),
                'model_must_supply':{'edit':['new_text'],'replace':['content'],'create':['content']},
                'rule':'Read bindings from candidate_plan; model supplies justified replacement text. '
                    'A plan never edits source. Current visibility, disk version and policy checks still apply.'}
        return deepcopy(state)
