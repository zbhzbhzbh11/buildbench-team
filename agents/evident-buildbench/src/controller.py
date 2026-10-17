"""Adapted EvidenT analysis → full-file editing → feedback → next attempt loop.

Upstream: zcyyc/EvidenT client.py/server.py, MIT, copyright 2026 EvidenT authors.
MCP is replaced by an in-process dispatcher; there is no second repair controller.
"""
import json, pathlib, time
from .file_tools import Files, inventory, tree_hash
from .evidence import EvidenceState
from .debian_tools import metadata, log_excerpt
from .provider import parse_response, IncompleteResponse
from .budget import BudgetExceeded
from .feedback import unavailable

PARAMETERS={
 'get_file_content_tool':{'file_path':'string'},
 'get_structure_of_files':{'path':'string'},
 'search_files':{'query':'string','path':'string'},
 'modify_file_tool':{'file_path':'string','new_content':'string','expected_hash':'string'},
 'apply_edits':{'file_path':'string','expected_hash':'string','edits':'array'},
 'log_anomaly_detection_tool':{},'read_log':{'start':'integer','end':'integer'},
 'dependency_constrain_tool':{},'arch_knowledge_search_tool':{'query':'string'},
 'check_build_result':{},'finish':{'summary':'string'}}
DESCRIPTIONS={
 'get_file_content_tool':'Read a full UTF8 file. Returns current hash for guarded full-file editing.',
 'get_structure_of_files':'List immediate directory entries; paths relative to source root.',
 'search_files':'Find literal text with file and line references, returns at most100 hits.',
 'modify_file_tool':'Replace entire existing file using full new_content and current expected_hash. Preserve checks and functionality. Blank content or suspicious large shrinkage is rejected; reread and provide the entire file.',
 'apply_edits':'For a large existing UTF8 file, replace a few exact unique old_text spans with new_text. Supply current expected_hash. All spans refer to the original text, must not overlap, and are committed atomically. Read current file after stale/ambiguous errors. Preserve tests and functionality.',
 'log_anomaly_detection_tool':'Latest complete build log reference plus line-numbered failure excerpts, not a full log.',
 'read_log':'Read exact original log lines by one-based inclusive range, up to2001 lines.',
 'dependency_constrain_tool':'Read Debian control, source format and ordered patch series. Already applied patches must not be applied twice.',
 'arch_knowledge_search_tool':'Get source-attributed applicable architecture references. May return no matches.',
 'check_build_result':'Ask configured external host to validate current hash. Competition returns unverified without build.',
 'finish':'End the current analysis/edit attempt with an honest summary. Without external evidence builds remain unverified.'}
def specs(names=None):
    def property_schema(kind):
        if kind=='array':return {'type':'array','minItems':1,'items':{'type':'object','properties':{'old_text':{'type':'string'},'new_text':{'type':'string'}},'required':['old_text','new_text'],'additionalProperties':False}}
        return {'type':kind}
    return [{'type':'function','name':n,'description':DESCRIPTIONS[n],'parameters':{'type':'object','properties':{k:property_schema(v) for k,v in a.items()},'required':list(a),'additionalProperties':False}} for n,a in PARAMETERS.items() if names is None or n in names]

def evidence_keys(tool,result):
    """Successful, observed facts only; query spelling/range metadata is not progress."""
    if isinstance(result,dict) and result.get('success') is False:return set()
    facts=[]
    if tool=='get_file_content_tool' and isinstance(result,dict) and result.get('complete'):
        facts=[('file',pathlib.PurePosixPath(result['path']).as_posix(),result['sha256'])]
    elif tool=='get_structure_of_files' and isinstance(result,list):
        facts=[('entry',entry['path'],entry['kind']) for entry in result]
    elif tool=='search_files' and isinstance(result,dict):
        facts=[('source_line',hit['path'],hit['line'],hit['text']) for hit in result.get('hits',[])]
    elif tool in ('read_log','log_anomaly_detection_tool') and isinstance(result,dict):
        facts=[('log_line',result.get('sha256'),line) for line in result.get('excerpt','').splitlines()]
    elif tool=='arch_knowledge_search_tool' and isinstance(result,dict):
        facts=[('knowledge',match) for match in result.get('matches',[])]
    elif tool=='dependency_constrain_tool' and isinstance(result,dict):
        if any(result.get(k) for k in ('control','package','source_format','patches','dependency_pool')):
            facts=[('dependencies',result)]
    return {json.dumps(fact,sort_keys=True,ensure_ascii=False) for fact in facts}

class AutoRepairClient:
    def __init__(self,context,provider,max_rounds=30,max_builds=3,stagnation=7,feedback_backend=None):
        self.context=context;self.provider=provider;self.max_rounds=max_rounds;self.max_builds=max_builds
        self.stagnation=stagnation;self.backend=feedback_backend;self.files=Files(context.repo,context.raw.get('patch_policy'))
        self.environment_hash=getattr(feedback_backend,'contract',{}).get('contract_sha256')
        self.initial=inventory(context.repo);self.initial_hash=tree_hash(context.repo)
        self.state=EvidenceState({'candidate_hash':self.initial_hash,'validator':'public_initial_log','status':'build_failed',
                                  'log_path':str(context.log),'excerpt':log_excerpt(context.log)})
        self.events=[];self.builds=0
    def current(self):return self.state.current(tree_hash(self.context.repo),self.environment_hash)
    def verify(self):
        h=tree_hash(self.context.repo)
        if self.context.mode!='development' or self.backend is None:return unavailable(h)
        if self.builds>=self.max_builds:return {**unavailable(h),'reason':'build_attempt_limit'}
        self.builds+=1;feedback=self.backend(h)
        self.state.update_feedback(feedback,h)
        return feedback
    def dispatch(self,name,raw):
        try:
            args=json.loads(raw)
            if name not in PARAMETERS or not isinstance(args,dict) or set(args)!=set(PARAMETERS[name]):raise ValueError('schema_mismatch')
            for k,v in args.items():
                if type(v)!=({'string':str,'integer':int,'array':list}[PARAMETERS[name][k]]):raise ValueError('invalid_type')
        except (ValueError,TypeError):return {'success':False,'error':'invalid_arguments','required':PARAMETERS.get(name)}
        try:
            if name=='get_file_content_tool':r=self.files.read(args['file_path'])
            elif name=='get_structure_of_files':r=self.files.list(args['path'])
            elif name=='search_files':r=self.files.search(**args)
            elif name=='modify_file_tool':
                r=self.files.replace(args['file_path'],args['new_content'],args['expected_hash']);self.state.edited(r,tree_hash(self.context.repo))
            elif name=='apply_edits':
                r=self.files.apply_edits(args['file_path'],args['expected_hash'],args['edits']);self.state.edited(r,tree_hash(self.context.repo))
            elif name=='dependency_constrain_tool':
                r=metadata(self.files);contract=getattr(self.backend,'contract',{})
                r.update(environment_hash=self.environment_hash,dependency_pool=[{k:d[k] for k in ('package','version','arch')} for d in contract.get('dependencies',[])],
                         dependency_scope='declared frozen pool, not a rolling APT availability claim; virtual Provides resolution remains unknown')
            elif name=='arch_knowledge_search_tool':r={'matches':self.state.knowledge,'history_case_library':'disabled_pending_overlap_review'}
            elif name in ('log_anomaly_detection_tool','read_log'):
                r=log_excerpt(self.state.feedback.get('log_path') or self.context.log,**args)
                r.update(candidate_hash=self.state.feedback.get('candidate_hash'),environment_hash=self.state.feedback.get('environment_hash'),
                         evidence_relation='current' if self.environment_hash is not None and self.state.feedback.get('candidate_hash')==tree_hash(self.context.repo) and self.state.feedback.get('environment_hash')==self.environment_hash else 'historical_reference')
            elif name=='check_build_result':r=self.verify()
            else:r={'success':True,'finish':True,'summary':args['summary']}
            if name in ('get_file_content_tool','dependency_constrain_tool','get_structure_of_files','search_files'):
                self.state.findings[name+json.dumps(args,sort_keys=True)]={'candidate_hash':tree_hash(self.context.repo),'result':r}
            return r
        except (OSError,ValueError,UnicodeError) as e:return {'success':False,'error':type(e).__name__,'reason':str(e)[:300]}
    def run(self):
        status='round_limit';reason='tool_round_limit';start=time.monotonic();stop=False
        prompt=pathlib.Path(__file__).with_name('prompt.txt').read_text(encoding='utf-8')
        attempts=self.max_builds if self.context.mode=='development' else 1
        for attempt in range(1,attempts+1):
            items=[{'role':'system','content':prompt},{'role':'user','content':json.dumps({
                'case_id':self.context.case_id,'source_arch':self.context.source_arch,'target_arch':self.context.target_arch,
                'target_profile':self.context.target_profile,
                'package_type':self.context.raw.get('package_type','deb'),
                'build_recipe':self.context.raw.get('build',{}).get('recipe'),
                'patch_policy':self.context.raw.get('patch_policy'),
                'mode':self.context.mode,'build_attempt':attempt,'evidence':self.current()},ensure_ascii=False)}]
            stagnant=0;force_finish=False;force_reason=None;observations=set();correction_pending=False;correction_used=False
            edited_in_attempt=False;checkpoint_interval=max(1,self.max_rounds//3)
            for turn in range(self.max_rounds+1):
                if turn==self.max_rounds:force_finish=True;force_reason='forced_finish_round_limit'
                correction_only=correction_pending and not force_finish;correction_pending=False
                if force_finish:items.append({'role':'user','content':'No more evidence gathering in this attempt. You must now call finish with an honest summary. Only finish is available; do not repeat an earlier tool call.'})
                elif correction_only:items.append({'role':'user','content':'The last edit had invalid arguments and wrote nothing. One correction is available before finish. Use modify_file_tool with file_path, ENTIRE new_content and expected_hash, or apply_edits with file_path, expected_hash and edits containing old_text/new_text. old_string/new_string are not this tool contract. Use the hash from the previous full read. No new reads or build requests are available in this correction; finish honestly if you cannot correct it safely.'})
                try:
                    names=['finish'] if force_finish else ['modify_file_tool','apply_edits','finish'] if correction_only else None
                    response=self.provider.request(items,specs(names),self.context.case_id,force='finish' if force_finish else None)
                    calls=parse_response(response)
                except BudgetExceeded:status='budget_exhausted';reason='model_budget_insufficient';stop=True;break
                except IncompleteResponse as e:status='model_error';reason=e.code;stop=True;break
                except Exception as e:status='model_error';reason=getattr(e,'safe_code',type(e).__name__);stop=True;break
                before=tree_hash(self.context.repo);items.extend(response['output'])
                self.events.append({'attempt':attempt,'turn':turn,'output':response['output']})
                finish=False;built=False;new_evidence=False;malformed_edit=False
                for c in calls:
                    if force_finish and c['name']!='finish':result={'success':False,'error':'finish_only_required'}
                    elif correction_only and c['name'] not in ('modify_file_tool','apply_edits','finish'):result={'success':False,'error':'edit_correction_only_required'}
                    else:result=self.dispatch(c['name'],c['arguments'])
                    if c['name'] in ('modify_file_tool','apply_edits') and isinstance(result,dict) and result.get('error')=='invalid_arguments':malformed_edit=True
                    self.events.append({'call_id':c['call_id'],'tool':c['name'],'result':result})
                    keys=evidence_keys(c['name'],result)
                    if keys-observations:new_evidence=True
                    observations.update(keys)
                    items.append({'type':'function_call_output','call_id':c['call_id'],'output':json.dumps(result,ensure_ascii=False)})
                    if result.get('finish') if isinstance(result,dict) else False:finish=True
                    if c['name']=='check_build_result' and isinstance(result,dict) and result.get('status')!='unverified':built=True
                current=self.current()
                if current['current_build_status']=='success':status='build_verified';reason='external_build_artifacts_verified';stop=True;break
                if finish:
                    status='completed';reason=force_reason or 'model_finish'
                    if self.context.mode=='development' and tree_hash(self.context.repo)!=self.initial_hash and current['current_build_status']=='unverified':
                        try:self.verify();built=True
                        except Exception as e:status='environment_error';reason=type(e).__name__;stop=True;break
                    break
                if built:status='build_failed';reason='external_build_failed';break
                if force_finish:status='stalled';reason='legal_finish_not_returned';stop=True;break
                edited=before!=tree_hash(self.context.repo);edited_in_attempt|=edited
                stagnant=stagnant+1 if not edited and not new_evidence else 0
                # New facts prevent stagnation, but do not justify spending every
                # remaining turn on unrelated reads. Advisory only: all safe tools
                # remain available and neither round nor build budgets increase.
                if not edited_in_attempt and new_evidence and (turn+1)%checkpoint_interval==0 and turn+1<self.max_rounds:
                    checkpoint={'type':'investigation_checkpoint','remaining_rounds':self.max_rounds-turn-1,
                        'remaining_builds':max(0,self.max_builds-self.builds),
                        'instruction':'State the first causal failure and one falsifiable hypothesis from observed facts. Choose a minimal reversible edit and development build feedback when supported. If a fact is still missing, name the specific discriminating read; do not expand into unrelated source areas. You may continue a justified investigation or finish unresolved. Preserve symbols, ABI, features and tests; no speculative success claims.'}
                    items.append({'role':'user','content':json.dumps(checkpoint)})
                    self.events.append({'attempt':attempt,'turn':turn,'checkpoint':checkpoint})
                if stagnant==max(1,self.stagnation-2):
                    items.append({'role':'user','content':'New reads add information but do not validate a repair. Briefly state known facts, unresolved questions and the next concrete edit or experiment; then act or finish honestly. Different-environment logs remain historical references.'})
                if stagnant>=self.stagnation:
                    if malformed_edit and not correction_used and turn+1<self.max_rounds:
                        correction_used=True;correction_pending=True
                    else:force_finish=True;force_reason='forced_finish_stagnation'
                self.events.append({'attempt':attempt,'turn':turn,'progress':{'new_evidence':new_evidence,
                    'stagnant_rounds':stagnant,'forced_finish_reason':force_reason,'edit_correction_pending':correction_pending}})
                if not calls:items.append({'role':'user','content':'Return an actual declared tool call or finish; prose does not complete the run.'})
            current=self.current()
            if stop or current['current_build_status']=='success' or self.context.mode!='development' or self.builds>=self.max_builds:break
            if status=='completed' and current['current_build_status']=='unverified':break
        final=inventory(self.context.repo);changed=sorted(n for n in set(final)|set(self.initial) if final.get(n)!=self.initial.get(n))
        result={'case_id':self.context.case_id,'mode':self.context.mode,'model_status':status,
                'candidate_status':'modified' if changed else 'unchanged','changed_paths':changed,'candidate_hash':tree_hash(self.context.repo),
                'initial_hash':self.initial_hash,'build_status':self.current()['current_build_status'] if changed or self.builds else 'unverified',
                'stop_reason':reason,'build_attempts':self.builds,'elapsed_seconds':round(time.monotonic()-start,3),'worktree':str(self.context.repo),
                'valid_repair':self.state.feedback.get('valid_repair',False),'candidate_quality':self.state.feedback.get('quality',{}),
                'environment_hash':self.state.feedback.get('environment_hash'),'source_export':self.state.feedback.get('source_export'),
                'validator':self.state.feedback.get('validator'),'build_receipt':self.state.feedback.get('build_receipt'),
                'verified_evidence_files':self.state.feedback.get('verified_evidence_files',[])}
        self.context.output.mkdir(parents=True,exist_ok=True)
        for name,value in [('case-result.json',result),('evidence-state.json',self.current()),('trajectory.json',self.events)]:
            (self.context.output/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        return result
