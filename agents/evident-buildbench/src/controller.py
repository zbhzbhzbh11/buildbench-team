from .tool_history import GuidanceQueue, close_unexecuted, validate_tool_history, record_aborted_transaction
"""Adapted EvidenT analysis → guarded editing → feedback → next attempt loop.

Upstream: zcyyc/EvidenT client.py/server.py, MIT, copyright 2026 EvidenT authors.
MCP is replaced by an in-process dispatcher; there is no second repair controller.
"""
import contextlib, copy, json, pathlib, time
from .file_tools import Files, FileEditError, EDIT_INTERFACE_VERSION, inventory, tree_hash
from .evidence import EvidenceState
from .debian_tools import metadata, log_excerpt
from .provider import parse_response, IncompleteResponse
from .budget import BudgetExceeded
from .feedback import unavailable
from .runtime import TimeBudget, TimeBudgetExceeded, activate
from .investigation_tools import InvestigationTools,TOOL_PARAMETERS

DECISION_POLICY_VERSION='evidence-to-candidate-v1'
ANALYSIS_CHECKPOINT_TURN=20
EMPTY_SEARCH_REMINDER=3

CHECKPOINT_MESSAGE=(
    '[analysis_checkpoint] Twenty tool interaction turns have produced no net candidate change in this attempt. '
    'Converge on the current failure, the supporting log/source locations, and the exact missing fact. '
    'If an evidence-based minimal repair is identified, read its target if needed, apply it, and hand the unverified candidate to external validation. '
    'Do not require a successful candidate build before making the candidate. '
    'Use further reads only for a specific gap that could change the repair; do not broaden searching without a hypothesis. '
    'If no defensible repair can be formed, finish with that specific blocker rather than fabricate an edit. '
    'All ordinary tools remain available; use actual declared calls and put the concise evidence/gap explanation in the finish summary.')

SEARCH_MESSAGE=(
    '[search_convergence] Several consecutive searches returned no matches. Negative results can be useful, '
    'but choose the next action to resolve a specific hypothesis instead of continuing broad searches. '
    'If the log and source already support a repair, apply the minimal candidate and hand it to external validation. '
    'Otherwise use a targeted read/search for the named missing fact, or finish honestly with the concrete blocker. '
    'This is a convergence reminder, not evidence that any particular fix is correct and not an instruction to invent a patch.')

PARAMETERS={
 'get_file_content_tool':{'file_path':'string'},
 'get_structure_of_files':{'path':'string'},
 'search_files':{'query':'string','path':'string'},
 'modify_file_tool':{'file_path':'string','new_content':'string','expected_hash':'string'},
 'edit_file_tool':{'file_path':'string','version_id':'string','replacements':{
     'type':'array','items':{'type':'object','properties':{'old_text':{'type':'string'},'new_text':{'type':'string'}},
                           'required':['old_text','new_text'],'additionalProperties':False}}},
 'log_anomaly_detection_tool':{},'read_log':{'start':'integer','end':'integer'},
 'dependency_constrain_tool':{},'arch_knowledge_search_tool':{'query':'string'},
 'check_build_result':{},'finish':{'summary':'string'},
 'query_dependencies':{'query':'string'},'read_diagnostics':{},
 'continue_repair':{'tool_name':'string','arguments':'string','reason':'string'}}
DESCRIPTIONS={
 'get_file_content_tool':'Read a complete UTF8 file. Internal source symlinks are readable; resolved_path is the canonical source-relative path to use for editing with the returned version_id or sha256. Writing through symlink aliases stays forbidden.',
 'get_structure_of_files':'List immediate directory entries; paths relative to source root.',
 'search_files':'Find literal text with canonical source-relative file and line references, returns at most100 hits. Follows internal source symlinks, skips external/protected/broken links and deduplicates targets.',
 'modify_file_tool':'Replace entire existing file using full new_content and current expected_hash. Preserve checks and functionality. Blank content or suspicious large shrinkage is rejected; reread and provide the entire file.',
 'edit_file_tool':'Preferred edit: replace exact unique old_text fragments in one file using its current version_id. All non-overlapping replacements match the same original file and commit together. Returns actual diff, hashes, changed and new version. On error follow recovery; do not switch blindly to full-file replacement.',
 'log_anomaly_detection_tool':'Latest complete build log reference plus line-numbered failure excerpts, not a full log.',
 'read_log':'Read exact original log lines by one-based inclusive range, up to2001 lines.',
 'dependency_constrain_tool':'Read Debian control, source format and ordered patch series. Already applied patches must not be applied twice.',
 'arch_knowledge_search_tool':'Get source-attributed applicable architecture references. May return no matches.',
 'check_build_result':'Ask configured external host to validate current hash. Competition returns unverified without build.',
 'finish':'End the current analysis/edit attempt with an honest summary. Without external evidence builds remain unverified.',
 'query_dependencies':'Ask a capable development host for bounded read-only frozen package evidence for an exact filename/package. Package contents do not prove installation. Unavailable in competition.',
 'read_diagnostics':'Read existing candidate-bound execution/crash evidence from host; never reruns tests or fabricates a stack.',
 'continue_repair':'Record a specific next-round read/search/query action and concrete reason when no new candidate exists. Does not itself execute, build, or add a round; host limits still apply.'}
PARAMETERS.update(TOOL_PARAMETERS)
PARAMETERS['read_diagnostics']={'evidence_id':'string','start':'integer','count':'integer'}
DESCRIPTIONS.update({
 'get_diagnostic_capabilities':'Read declared host capabilities and retained step IDs. Does not execute diagnostics.',
 'record_investigation':'Record JSON issue_id, question, facts, missing_evidence, next_action, optional stop_reason and evidence-linked relation. Reads alone are not progress.',
 'record_repair':'Record JSON hypothesis, original_failure, prerequisites (objects), intended_changes, expected_observation (objects with observation_id), unresolved_edges. Boolean fields must be booleans. Advice, not an edit gate.',
 'update_hypothesis':'Apply event_json with event_id, hypothesis_id, expected_revision, state, reason, evidence_refs and source. Replay is idempotent; do not invent evidence.',
 'request_diagnostic':'Request host-listed link_failure or test_crash using kind, step_id, question. No commands; host enforces capability and activity budget.',
 'read_diagnostics':'With no arguments read existing host candidate diagnostics; with evidence_id/start/count read indexed evidence. Never executes.'})

def specs(names=None):
    return [{'type':'function','name':n,'description':DESCRIPTIONS[n],'parameters':{'type':'object','properties':{k:{'type':v} if isinstance(v,str) else copy.deepcopy(v) for k,v in a.items()},'required':[] if n=='read_diagnostics' else list(a),'additionalProperties':False}} for n,a in PARAMETERS.items() if names is None or n in names]

def valid_argument(value,schema):
    if isinstance(schema,str):return type(value) is {'string':str,'integer':int}[schema]
    if schema['type']=='array':return type(value) is list and all(valid_argument(item,schema['items']) for item in value)
    if schema['type']=='object':
        return (type(value) is dict and set(value)==set(schema['required']) and
                all(valid_argument(value[key],schema['properties'][key]) for key in value))
    return valid_argument(value,schema['type'])

def validate_arguments(name,args):
    def invalid(field,expected):
        return {'success':False,'error':'invalid_arguments','field':field,'expected':expected,
                'required':PARAMETERS.get(name),'hint':'Correct the field and retry within the remaining budget.'}
    if name not in PARAMETERS:return invalid('tool_name','declared tool')
    if type(args) is not dict:return invalid('$','object')
    if name=='read_diagnostics' and not args:return None
    for key,schema in PARAMETERS[name].items():
        if key not in args:return invalid(key,'required field')
        if not valid_argument(args[key],schema):return invalid(key,schema)
    if set(args)-set(PARAMETERS[name]):return invalid(sorted(set(args)-set(PARAMETERS[name]))[0],'no additional fields')
    return None

class AutoRepairClient(InvestigationTools):
    def __init__(self,context,provider,max_rounds=30,max_builds=3,stagnation=7,feedback_backend=None,time_budget=None):
        self.time_budget=time_budget or TimeBudget.from_environment()
        if hasattr(provider,'time_budget'):provider.time_budget=self.time_budget
        self.context=context;self.provider=provider;self.max_rounds=max_rounds;self.max_builds=max_builds
        self.stagnation=stagnation;self.backend=feedback_backend;self.files=Files(context.repo)
        self.initial=inventory(context.repo);self.initial_hash=tree_hash(context.repo)
        self.state=EvidenceState({'candidate_hash':self.initial_hash,'validator':'public_initial_log','status':'build_failed',
                                  'log_path':str(context.log),'excerpt':log_excerpt(context.log)})
        self.events=[];self.builds=0
        self.managed_feedback=bool(getattr(feedback_backend,'round_managed',False))
        self.rounds=[];self.attempt=0;self.validated_hashes={self.initial_hash};self.validation_skip=None
        self.protocol=getattr(feedback_backend,'protocol','agent-feedback-v1')
        self.validation_requests=0;self.next_action=None;self.used_continuations=set()
        self.init_investigation()
    def verify(self):
        if self.protocol=='agent-feedback-v2':
            from .managed import verify_v2
            return verify_v2(self)
        h=tree_hash(self.context.repo)
        if self.context.mode!='development' or self.backend is None:return unavailable(h)
        if self.builds>=self.max_builds:return {**unavailable(h),'reason':'build_attempt_limit'}
        if self.managed_feedback:
            if self.builds>self.attempt_build_start:return self.state.feedback if self.state.feedback.get('candidate_hash')==h else unavailable(h)
            if h in self.validated_hashes:
                self.validation_skip='no_new_candidate' if h==self.round_input_hash else 'repeated_candidate'
                return {**unavailable(h),'reason':self.validation_skip}
            self._record_round('candidate_ready')
        self.builds+=1;self.validation_skip=None
        wait=self.time_budget.exclude_build() if self.managed_feedback else contextlib.nullcontext()
        with wait:feedback=self.backend(h)
        self.state.update_feedback(feedback,h)
        self.validated_hashes.add(h)
        return feedback
    def _record_round(self,status):
        if not self.managed_feedback or not self.attempt:return
        current=self.state.current(tree_hash(self.context.repo))
        report={'round':self.attempt,'input_candidate_hash':self.round_input_hash,
                'candidate_hash':current['candidate_hash'],'status':status,'feedback':current['feedback'],
                'agent_elapsed_seconds':round(self.time_budget.active_elapsed(),3),
                'build_elapsed_seconds':round(self.time_budget.paused,3)}
        if len(self.rounds)<self.attempt:self.rounds.append(report)
        else:self.rounds[self.attempt-1]=report
        dest=self.context.output/'rounds'/f'{self.attempt:03d}';dest.mkdir(parents=True,exist_ok=True)
        for name,data in (('round-result.json',report),('trajectory.json',self.events[self.attempt_event_start:]),('evidence-state.json',current)):
            (dest/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    def dispatch(self,name,raw):
        try:
            args=json.loads(raw)
            invalid=validate_arguments(name,args)
            if invalid:return invalid
        except (ValueError,TypeError):return {'success':False,'error':'invalid_arguments','required':PARAMETERS.get(name)}
        try:
            if name in TOOL_PARAMETERS:return self.investigation_dispatch(name,args)
            if name=='read_diagnostics' and args:return self.state.investigation.read(args['evidence_id'],args['start'],args['count'])
            if name=='get_file_content_tool':
                r=self.files.read(args['file_path'])
                r['evidence_id']=self.state.investigation.index_file(self.files.path(r.get('resolved_path',args['file_path'])),tree_hash(self.context.repo),'source')
            elif name=='get_structure_of_files':r=self.files.list(args['path'])
            elif name=='search_files':r=self.files.search(**args)
            elif name=='modify_file_tool':
                r=self.files.replace(args['file_path'],args['new_content'],args['expected_hash']);self.state.edited(r,tree_hash(self.context.repo))
            elif name=='edit_file_tool':
                r=self.files.edit(args['file_path'],args['version_id'],args['replacements']);self.state.edited(r,tree_hash(self.context.repo))
            elif name=='dependency_constrain_tool':r=metadata(self.files)
            elif name=='arch_knowledge_search_tool':r={'matches':self.state.knowledge,'history_case_library':'disabled_pending_overlap_review'}
            elif name in ('log_anomaly_detection_tool','read_log'):
                r=log_excerpt(self.state.feedback.get('log_path') or self.context.log,**args)
                r['evidence_id']=self.state.investigation.index_file(self.state.feedback.get('log_path') or self.context.log,
                    self.state.feedback.get('candidate_hash',self.initial_hash),'build_log')
            elif name=='check_build_result':r=self.verify()
            elif name in ('query_dependencies','read_diagnostics'):
                if self.context.mode!='development' or self.protocol!='agent-feedback-v2':r={'status':'unavailable','reason':'host_capability_unavailable'}
                else:r=self.backend.request(tree_hash(self.context.repo),self.attempt,'dependencies' if name=='query_dependencies' else 'diagnostics',args)
            elif name=='continue_repair':
                from .managed import continuation
                r=continuation(self,args)
            else:r=self.investigation_finish(args['summary'])
            if name in ('dependency_constrain_tool','get_structure_of_files','search_files'):
                self.state.findings[name+json.dumps(args,sort_keys=True)]={'candidate_hash':tree_hash(self.context.repo),'result':r}
            return r
        except TimeBudgetExceeded:raise
        except FileEditError as e:return {'success':False,'error':e.code,'recovery':e.recovery}
        except (OSError,ValueError,UnicodeError) as e:return {'success':False,'error':type(e).__name__,'reason':str(e)[:300]}
    def run(self):
        with activate(self.time_budget):
            try:
                return self._run()
            except TimeBudgetExceeded:
                pass
        with activate(None):self._record_round('time_budget_exhausted')
        return self._finalize('time_budget_exhausted','time_budget_exhausted')
    def _run(self):
        if self.protocol=='agent-feedback-v2':
            from .managed import run_managed
            return run_managed(self)
        status='round_limit';reason='tool_round_limit';stop=False
        prompt=pathlib.Path(__file__).with_name('prompt.txt').read_text(encoding='utf-8')
        if self.context.input_format=='task.json':
            prompt+=('\nThis run uses the official task.json interface. Package format and architectures '
                     'are not specified by that input; unspecified is not an architecture. Identify them '
                     'from the actual worktree, manifest and initial failure log. The earlier Debian-specific '
                     'guidance applies only when Debian packaging is actually present. RPM .spec files are '
                     'valid repair targets when supported by the evidence. Paths remain relative to the '
                     'package worktree, including any input/ subtree. Never invent missing metadata.\n')
        attempts=self.max_builds if self.context.mode=='development' else 1
        for attempt in range(1,attempts+1):
            if self.managed_feedback:
                self.time_budget.start_round(attempt);self.backend.round=attempt
                self.attempt=attempt;self.attempt_build_start=self.builds;self.attempt_event_start=len(self.events)
                self.round_input_hash=tree_hash(self.context.repo)
            items=[{'role':'system','content':prompt},{'role':'user','content':json.dumps({
                'case_id':self.context.case_id,'source_arch':self.context.source_arch,'target_arch':self.context.target_arch,
                'mode':self.context.mode,'build_attempt':attempt,
                'evidence':self.state.current(tree_hash(self.context.repo))},ensure_ascii=False)}]
            stagnant=0;force_finish=False;observations=set();force_reason=None
            attempt_hash=tree_hash(self.context.repo);empty_search_streak=0;search_guided=False
            guidance=GuidanceQueue()
            def guide(reason,message,turn,event_id=None):
                guidance.add(reason,message,turn,event_id)
                self.events.append({'event':'decision_guidance','reason':reason,'attempt':attempt,'turn':turn,
                                    'candidate_hash':tree_hash(self.context.repo),'message':message})
            for turn in range(self.max_rounds+1):
                self.time_budget.check()
                if turn==self.max_rounds:
                    if not force_finish:force_reason='tool_round_limit'
                    force_finish=True
                if not force_finish and turn==ANALYSIS_CHECKPOINT_TURN and tree_hash(self.context.repo)==attempt_hash:
                    guide('analysis_checkpoint',CHECKPOINT_MESSAGE,turn)
                if force_finish:items.append({'role':'user','content':'No more evidence gathering in this attempt. You must now call finish with an honest summary. Only finish is available; do not repeat an earlier tool call.'})
                try:
                    guidance.flush(items,self.events,self.time_budget)
                    response=self.provider.request(items,specs(['finish'] if force_finish else None),self.context.case_id,force='finish' if force_finish else None)
                    calls=parse_response(response)
                except TimeBudgetExceeded:raise
                except BudgetExceeded:status='budget_exhausted';reason='model_budget_insufficient';stop=True;break
                except IncompleteResponse as e:status='model_error';reason=e.code;stop=True;break
                except Exception as e:
                    self.time_budget.check()
                    status='model_error';reason=type(e).__name__;stop=True;break
                before=tree_hash(self.context.repo);items.extend(response['output'])
                self.events.append({'attempt':attempt,'turn':turn,'output':response['output']})
                finish=False;built=False;new_evidence=False
                for c in calls:
                    self.time_budget.check()
                    self.forced_finish=force_finish
                    if force_finish and c['name']!='finish':result={'success':False,'error':'finish_only_required'}
                    else:
                        try:result=self.dispatch(c['name'],c['arguments'])
                        except Exception as error:
                            record_aborted_transaction(items,calls,error,self.context.output);raise
                    self.events.append({'call_id':c['call_id'],'tool':c['name'],'result':result})
                    if not force_finish and self.investigation_checkpoint(c['name'],result):
                        guide('investigation_checkpoint','Name the missing evidence and switch to a concrete acquisition action. Read existing indexed logs before requesting host diagnostics; record a specific capability/material/budget gap if stopping.',turn,c['call_id'])
                    if c['name']=='search_files' and isinstance(result,dict) and isinstance(result.get('hits'),list):
                        empty_search_streak=0 if result['hits'] else empty_search_streak+1
                    elif isinstance(result,dict) and (result.get('complete') or result.get('changed')):
                        empty_search_streak=0
                    if c['name'] not in ('finish','modify_file_tool','edit_file_tool','check_build_result') and not (isinstance(result,dict) and result.get('success') is False):
                        observation=json.dumps({'tool':c['name'],'result':result},sort_keys=True,ensure_ascii=False)
                        if observation not in observations:new_evidence=True;observations.add(observation)
                    items.append({'type':'function_call_output','call_id':c['call_id'],'output':json.dumps(result,ensure_ascii=False)})
                    if self.managed_feedback and self.builds>self.attempt_build_start:
                        built=True;break  # One submitted candidate ends this repair attempt.
                    if result.get('finish') if isinstance(result,dict) else False:finish=True
                    if c['name']=='check_build_result' and isinstance(result,dict) and result.get('status')!='unverified':built=True
                close_unexecuted(items,calls,'build_ends_round',self.events)
                guidance.flush(items,self.events,self.time_budget)
                current=self.state.current(tree_hash(self.context.repo))
                if current['current_build_status']=='success':status='build_verified';reason='external_build_artifacts_verified';stop=True;break
                if finish:
                    status='completed';reason='model_finish'
                    if force_finish:
                        reason=force_reason+('_no_candidate' if tree_hash(self.context.repo)==attempt_hash else '_candidate')
                    attempt_initial=self.round_input_hash if self.managed_feedback else self.initial_hash
                    if self.context.mode=='development' and tree_hash(self.context.repo)!=attempt_initial and current['current_build_status']=='unverified':
                        try:self.verify();built=True
                        except Exception as e:status='environment_error';reason=type(e).__name__;stop=True;break
                    break
                if built:status='build_failed';reason='external_build_failed';break
                if force_finish:status='stalled';reason='legal_finish_not_returned';stop=True;break
                stagnant=stagnant+1 if before==tree_hash(self.context.repo) and not new_evidence else 0
                if stagnant>=self.stagnation:force_finish=True;force_reason='stagnation'
                if not force_finish and not search_guided and empty_search_streak>=EMPTY_SEARCH_REMINDER and tree_hash(self.context.repo)==attempt_hash:
                    guide('empty_search_streak',SEARCH_MESSAGE,turn+1);search_guided=True
                if not calls:items.append({'role':'user','content':'Return an actual declared tool call or finish; prose does not complete the run.'})
            current=self.state.current(tree_hash(self.context.repo))
            if self.managed_feedback:
                self._record_round(status)
                if current['current_build_status']=='success':
                    status='build_verified';reason='external_build_artifacts_verified';break
                if current['current_build_status'] in ('environment_error','timeout'):
                    status='environment_error';reason=current['current_build_status'];break
                if not stop and self.builds==self.attempt_build_start:
                    if self.validation_skip:reason=self.validation_skip
                    elif reason=='model_finish':reason='no_new_candidate'
                    break
                if attempt==attempts and not stop:
                    status='round_limit';reason='repair_round_limit'
            if stop or current['current_build_status']=='success' or self.context.mode!='development' or self.builds>=self.max_builds:break
            if status=='completed' and current['current_build_status']=='unverified':break
        with activate(None):
            return self._finalize(status,reason)
    def _finalize(self,status,reason):
        final=inventory(self.context.repo);changed=sorted(n for n in set(final)|set(self.initial) if final.get(n)!=self.initial.get(n))
        result={'case_id':self.context.case_id,'mode':self.context.mode,'model_status':status,'edit_interface_version':EDIT_INTERFACE_VERSION,
                'decision_policy_version':DECISION_POLICY_VERSION,
                'decision_guidance_count':sum(e.get('event')=='decision_guidance' for e in self.events),
                'candidate_status':'modified' if changed else 'unchanged','changed_paths':changed,'candidate_hash':tree_hash(self.context.repo),
                'initial_hash':self.initial_hash,'build_status':self.state.current(tree_hash(self.context.repo))['current_build_status'] if changed or self.builds else 'unverified',
                'stop_reason':reason,'build_attempts':self.builds,'elapsed_seconds':round(self.time_budget.clock()-getattr(self.time_budget,'episode_started',self.time_budget.started),3),'worktree':str(self.context.repo)}
        if self.managed_feedback:result['rounds']=self.rounds
        if self.protocol=='agent-feedback-v2':
            current=self.state.current(tree_hash(self.context.repo))['feedback']
            bound=current.get('candidate_hash')==result['candidate_hash']
            result.update(repair_protocol=self.protocol,validation_requests=self.validation_requests,
                          patch_review=current.get('patch_review',{'status':'not_run'}) if bound else {'status':'not_run'},
                          effective_repair=current.get('effective_repair','pending') if bound else 'pending')
        self.context.output.mkdir(parents=True,exist_ok=True)
        for name,value in [('case-result.json',result),('evidence-state.json',self.state.current(tree_hash(self.context.repo))),('trajectory.json',self.events)]:
            (self.context.output/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        return result
