"""Adapted EvidenT analysis → full-file editing → feedback → next attempt loop.

Upstream: zcyyc/EvidenT client.py/server.py, MIT, copyright 2026 EvidenT authors.
MCP is replaced by an in-process dispatcher; there is no second repair controller.
"""
import json, pathlib, re, time
from .file_tools import Files, inventory, tree_hash, digest
from .evidence import EvidenceState
from .debian_tools import metadata, log_excerpt
from .provider import parse_response, IncompleteResponse
from .budget import BudgetExceeded
from .feedback import unavailable
from .knowledge import ArchitectureKnowledge
from .history import BuildHistory

PARAMETERS={
 'get_file_content_tool':{'file_path':'string'},
 'get_structure_of_files':{'path':'string'},
 'search_files':{'query':'string','path':'string'},
 'modify_file_tool':{'file_path':'string','new_content':'string','expected_hash':'string',
                     'knowledge_ids':'array','knowledge_reason':'string'},
 'log_anomaly_detection_tool':{},'read_log':{'start':'integer','end':'integer'},
 'dependency_constrain_tool':{},'arch_knowledge_search_tool':{'query':'string'},
 'arch_knowledge_read_tool':{'record_id':'string','start':'integer'},
 'history_case_tool':{'query_log':'string'},
 'history_case_read_tool':{'record_id':'string','start':'integer','library_sha256':'string'},
 'check_build_result':{},'finish':{'summary':'string'}}
DESCRIPTIONS={
 'get_file_content_tool':'Read a full UTF8 file. Returns current hash for guarded full-file editing.',
 'get_structure_of_files':'List immediate directory entries; paths relative to source root.',
 'search_files':'Find literal text with file and line references, returns at most100 hits.',
 'modify_file_tool':'Replace entire existing file using full new_content and current expected_hash after controller preflight is delivered. List only model-visible knowledge_ids actually adopted and explain applicability in knowledge_reason. Use [] with a source/log-based reason if no reference applies. Unknown/stale IDs are rejected. Preserve checks and functionality; blank content or suspicious large shrinkage is rejected.',
 'log_anomaly_detection_tool':'Latest complete build log reference plus line-numbered failure excerpts, not a full log.',
 'read_log':'Read exact original log lines by one-based inclusive range, up to2001 lines.',
 'dependency_constrain_tool':'Read Debian control, source format and ordered patch series. Already applied patches must not be applied twice.',
 'arch_knowledge_search_tool':'Search offline target/source architecture CSVs using exact errors, compiler options or API symbols. Returns bounded passages, architecture roles, sources and version hashes; unrelated queries may have no matches.',
 'arch_knowledge_read_tool':'Read up to 4000 characters of a returned architecture reference by its exact id, starting at a zero-based character offset. Follow next_start to continue.',
 'history_case_tool':'Search reviewed historical build diagnostics. Returns at most three bounded references, separated confirmed historical methods and unverified suggestions, source links, domain and applicability. Platform advice may be outside editable package scope. Current package identity and configured overlaps are excluded. Historical feedback never proves the current repair.',
 'history_case_read_tool':'Expand a model-visible historical case using its exact record_id and library_sha256. Returns up to 4000 characters of the complete policy-filtered JSON reference. Follow next_start; concatenate pages with identical content_sha256. Exclusions, disabled/hide policies and version checks still apply.',
 'check_build_result':'Ask configured external host to validate current hash. Competition returns unverified without build.',
 'finish':'End the current analysis/edit attempt with an honest summary. Without external evidence builds remain unverified.'}
def specs(names=None):
    return [{'type':'function','name':n,'description':DESCRIPTIONS[n],'parameters':{'type':'object','properties':{k:({'type':v,'items':{'type':'string'}} if v=='array' else {'type':v}) for k,v in a.items()},'required':list(a),'additionalProperties':False}} for n,a in PARAMETERS.items() if names is None or n in names]

OPTIONAL_KNOWLEDGE={'arch_knowledge_search_tool','arch_knowledge_read_tool','history_case_tool','history_case_read_tool'}

class AutoRepairClient:
    def __init__(self,context,provider,max_rounds=30,max_builds=3,stagnation=7,feedback_backend=None,knowledge=None,history_library=None):
        self.context=context;self.provider=provider;self.max_rounds=max_rounds;self.max_builds=max_builds
        self.stagnation=stagnation;self.backend=feedback_backend;self.files=Files(context.repo)
        self.initial=inventory(context.repo);self.initial_hash=tree_hash(context.repo)
        self.state=EvidenceState({'candidate_hash':self.initial_hash,'validator':'public_initial_log','status':'build_failed',
                                  'log_path':str(context.log),'excerpt':log_excerpt(context.log)})
        self.events=[];self.builds=0
        self.knowledge=knowledge if knowledge is not None else ArchitectureKnowledge()
        self.history_library=history_library if history_library is not None else BuildHistory()
        self.initial_history_scope=self._history_scope()
        self.preflight=None;self.preflight_delivered=False
        self.references={};self.pending_references={};self.retrieval_closed=None
    def _history_scope(self):
        # The repair model can edit Debian recipes; overlap guards must retain
        # the original source identity even if those files are renamed/deleted.
        raw=self.context.raw
        names=[]
        package=raw.get('package')
        if isinstance(package,str):names.append(package)
        elif isinstance(package,dict) and isinstance(package.get('name'),str):names.append(package['name'])
        errors=[]
        # Identity must not depend on unrelated source-format/patch metadata.
        for name in ('control','changelog'):
            try:
                path=self.files.path('debian/'+name)
                if not path.is_file():continue
                text=self.files.read('debian/'+name)['content']
                if name=='control':
                    names += [line.split(':',1)[1].strip() for line in text.splitlines() if line.startswith('Source:')]
                else:
                    match=re.match(r'(\S+)\s+\(',text)
                    if match:names.append(match[1])
            except (OSError,ValueError,UnicodeError):
                errors.append('initial_package_identity_unreadable:'+name)
        patches=raw.get('patch_ids',[])
        invalid_patches=not isinstance(patches,list) or any(not isinstance(p,str) for p in patches)
        if invalid_patches:errors.append('invalid_case_patch_ids')
        self.history_scope_error=';'.join(errors)
        return {'packages':tuple(sorted(set(n for n in names if n))),
                'source_urls':tuple(raw[k] for k in ('source_url','upstream_url') if isinstance(raw.get(k),str)),
                'patch_ids':tuple(patches) if not invalid_patches else ()}
    def verify(self):
        h=tree_hash(self.context.repo)
        if self.context.mode!='development' or self.backend is None:return unavailable(h)
        if self.builds>=self.max_builds:return {**unavailable(h),'reason':'build_attempt_limit'}
        self.builds+=1;feedback=self.backend(h)
        self.state.update_feedback(feedback,h)
        self.preflight=None;self.preflight_delivered=False
        self.references={};self.pending_references={}
        return feedback
    def _budget_policy(self,items):
        if self.retrieval_closed or not hasattr(self.provider,'budget_status'):return
        budget=self.provider.budget_status(items,specs())
        reserve=max(0.5,2*budget['next_reservation_cny'])
        if budget['remaining_cny']<=reserve:
            self.retrieval_closed={'status':'budget_closed','reason':'reserve_for_edit_and_validation',
                                   'closing_threshold_cny':reserve,**budget}
            self.events.append({'event':'retrieval_closed',**self.retrieval_closed})
    def _preflight(self):
        """Local lookups are controller-owned; no extra model request is needed."""
        value={'candidate_hash':tree_hash(self.context.repo),'feedback_candidate_hash':self.state.feedback.get('candidate_hash'),
               'log_path':self.state.feedback.get('log_path'),'log_sha256':None}
        try:
            log=log_excerpt(value['log_path'])
            value['log_sha256']=log['sha256']
            try:details=metadata(self.files)
            except (OSError,ValueError) as exc:
                details={};value['metadata_error']=str(exc)[:200]
            text=log['excerpt']
            # Keep the earliest causal diagnostics as well as the tail. The
            # original log remains available through read_log for exact ranges.
            query='\n'.join([str(details.get('package') or ''),str(details.get('version') or ''),
                             text[:8500],text[-2500:] if len(text)>8500 else ''])[:12000]
            value['query']=query
        except (OSError,ValueError,TypeError) as exc:
            value['query']='';value['log_error']=str(exc)[:200]
        for key,name,arg in (('architecture','arch_knowledge_search_tool','query'),('history','history_case_tool','query_log')):
            if self.retrieval_closed:
                result={**self.retrieval_closed,'matches':[]}
            elif value.get('log_error'):
                result={'status':'unavailable','matches':[],'reason':'latest_failure_log_unavailable'}
            else:
                result=self.dispatch(name,json.dumps({arg:value['query']}))
            value[key]=result
            self.events.append({'origin':'controller_preflight','tool':name,'result':result,
                                'log_sha256':value['log_sha256']})
        self.preflight=value
        return value
    def _remember(self,result,library):
        for hit in result.get('matches',[]):
            self.pending_references[hit['id']]={k:hit[k] for k in
                ('id','title','library_sha256','content_sha256','source_record_sha256','source_url','sources','architecture','role') if k in hit}
            self.pending_references[hit['id']].update(library=library,corpus_version=result.get('corpus_version'),
                lookup_candidate_hash=tree_hash(self.context.repo),feedback_candidate_hash=self.state.feedback.get('candidate_hash'),
                feedback_log_path=self.state.feedback.get('log_path'))
    def _knowledge_usage(self,ids,reason):
        if not reason.strip() or len(reason)>4000 or len(ids)>10 or len(ids)!=len(set(ids)):
            raise ValueError('knowledge_reason_required_or_invalid_ids')
        if any(record_id not in self.references for record_id in ids):
            raise ValueError('unknown_or_stale_knowledge_reference')
        return {'kind':'model_declared_adoption' if ids else 'source_log_only',
                'reason':reason,'references':[dict(self.references[i]) for i in ids],
                'before_candidate_hash':tree_hash(self.context.repo),
                'preflight_log_sha256':self.preflight.get('log_sha256') if self.preflight else None,
                'independent_effect_verified':False}
    def dispatch(self,name,raw):
        try:
            args=json.loads(raw)
            if name not in PARAMETERS or not isinstance(args,dict) or set(args)!=set(PARAMETERS[name]):raise ValueError('schema_mismatch')
            for k,v in args.items():
                if type(v)!=({'string':str,'integer':int,'array':list}[PARAMETERS[name][k]]):raise ValueError('invalid_type')
                if PARAMETERS[name][k]=='array' and any(not isinstance(x,str) or not x for x in v):raise ValueError('invalid_reference_ids')
        except (ValueError,TypeError):return {'success':False,'error':'invalid_arguments','required':PARAMETERS.get(name)}
        try:
            if name in OPTIONAL_KNOWLEDGE and self.retrieval_closed:
                return {**self.retrieval_closed,'matches':[]}
            if name=='get_file_content_tool':r=self.files.read(args['file_path'])
            elif name=='get_structure_of_files':r=self.files.list(args['path'])
            elif name=='search_files':r=self.files.search(**args)
            elif name=='modify_file_tool':
                if not self.preflight_delivered:return {'success':False,'error':'knowledge_preflight_required'}
                usage=self._knowledge_usage(args['knowledge_ids'],args['knowledge_reason'])
                r=self.files.replace(args['file_path'],args['new_content'],args['expected_hash'])
                r['knowledge_usage']=usage
                self.state.edited(r,tree_hash(self.context.repo))
            elif name=='dependency_constrain_tool':r=metadata(self.files)
            elif name=='arch_knowledge_search_tool':
                r=self.knowledge.search(args['query'],self.context.target_arch,self.context.source_arch)
                self.state.knowledge=r['matches']
                r={**r,'query':args['query'][:12000],'candidate_hash':tree_hash(self.context.repo),
                   'feedback_log_path':self.state.feedback.get('log_path'),
                   'history_case_library':'separate_history_case_tool'}
                self._remember(r,'architecture')
            elif name=='arch_knowledge_read_tool':
                r=self.knowledge.read(args['record_id'],args['start'],self.context.target_arch,self.context.source_arch)
            elif name=='history_case_tool':
                if self.history_scope_error:raise ValueError(self.history_scope_error)
                r=self.history_library.search(args['query_log'],**self.initial_history_scope)
                self.state.historical_knowledge=r['matches']
                r={**r,'query_log':args['query_log'][:12000],'candidate_hash':tree_hash(self.context.repo),
                   'feedback_log_path':self.state.feedback.get('log_path')}
                self._remember(r,'history')
            elif name=='history_case_read_tool':
                reference=self.references.get(args['record_id'],{})
                if reference.get('library')!='history' or reference.get('library_sha256')!=args['library_sha256']:
                    raise ValueError('unknown_or_stale_knowledge_reference')
                if self.history_scope_error:raise ValueError(self.history_scope_error)
                r=self.history_library.read(args['record_id'],args['start'],args['library_sha256'],**self.initial_history_scope)
            elif name in ('log_anomaly_detection_tool','read_log'):
                r=log_excerpt(self.state.feedback.get('log_path') or self.context.log,**args)
            elif name=='check_build_result':r=self.verify()
            else:r={'success':True,'finish':True,'summary':args['summary']}
            if name in ('dependency_constrain_tool','get_structure_of_files','search_files'):
                self.state.findings[name+json.dumps(args,sort_keys=True)]={'candidate_hash':tree_hash(self.context.repo),'result':r}
            return r
        except (OSError,ValueError,UnicodeError) as e:
            result={'success':False,'error':type(e).__name__,'reason':str(e)[:300]}
            return {**result,'status':'unavailable','matches':[]} if name in OPTIONAL_KNOWLEDGE else result
    def run(self):
        status='round_limit';reason='tool_round_limit';start=time.monotonic();stop=False
        prompt=pathlib.Path(__file__).with_name('prompt.txt').read_text(encoding='utf-8')
        attempts=self.max_builds if self.context.mode=='development' else 1
        for attempt in range(1,attempts+1):
            self._budget_policy([])
            preflight=self._preflight()
            evidence=self.state.current(tree_hash(self.context.repo))
            # The preflight contains these references in full already.
            evidence={k:v for k,v in evidence.items() if k not in ('knowledge','historical_knowledge')}
            items=[{'role':'system','content':prompt},{'role':'user','content':json.dumps({
                'case_id':self.context.case_id,'source_arch':self.context.source_arch,'target_arch':self.context.target_arch,
                'mode':self.context.mode,'build_attempt':attempt,'evidence':evidence,
                'knowledge_preflight':preflight},ensure_ascii=False)}]
            stagnant=0;force_finish=False;observations=set()
            for turn in range(self.max_rounds+1):
                was_closed=bool(self.retrieval_closed);self._budget_policy(items)
                if self.retrieval_closed and not was_closed:
                    items.append({'role':'user','content':'Optional knowledge search and expansion are now budget_closed. Use already delivered references and source/log evidence; prioritize a minimal complete edit, validation when available, and an honest finish.'})
                if turn==self.max_rounds:force_finish=True
                if force_finish:items.append({'role':'user','content':'No more evidence gathering in this attempt. You must now call finish with an honest summary. Only finish is available; do not repeat an earlier tool call.'})
                try:
                    names=['finish'] if force_finish else ([n for n in PARAMETERS if n not in OPTIONAL_KNOWLEDGE] if self.retrieval_closed else None)
                    response=self.provider.request(items,specs(names),self.context.case_id,force='finish' if force_finish else None)
                    calls=parse_response(response)
                    self.references.update(self.pending_references);self.pending_references={}
                    self.preflight_delivered=True
                    # The request itself may cross the closing threshold.
                    # Reject optional calls returned by that request too.
                    self._budget_policy(items)
                except BudgetExceeded:status='budget_exhausted';reason='model_budget_insufficient';stop=True;break
                except IncompleteResponse as e:status='model_error';reason=e.code;stop=True;break
                except Exception as e:status='model_error';reason=type(e).__name__;stop=True;break
                before=tree_hash(self.context.repo);items.extend(response['output'])
                self.events.append({'attempt':attempt,'turn':turn,'output':response['output']})
                finish=False;built=False;new_evidence=False
                for c in calls:
                    if force_finish and c['name']!='finish':result={'success':False,'error':'finish_only_required'}
                    else:result=self.dispatch(c['name'],c['arguments'])
                    self.events.append({'call_id':c['call_id'],'tool':c['name'],'result':result})
                    if c['name'] not in ('finish','modify_file_tool','check_build_result') and not (isinstance(result,dict) and result.get('success') is False):
                        observation=json.dumps({'tool':c['name'],'result':result},sort_keys=True,ensure_ascii=False)
                        if observation not in observations:new_evidence=True;observations.add(observation)
                    items.append({'type':'function_call_output','call_id':c['call_id'],'output':json.dumps(result,ensure_ascii=False)})
                    if result.get('finish') if isinstance(result,dict) else False:finish=True
                    if c['name']=='check_build_result' and isinstance(result,dict) and result.get('status')!='unverified':built=True
                current=self.state.current(tree_hash(self.context.repo))
                if current['current_build_status']=='success':status='build_verified';reason='external_build_artifacts_verified';stop=True;break
                if finish:
                    status='completed';reason='model_finish'
                    if self.context.mode=='development' and tree_hash(self.context.repo)!=self.initial_hash and current['current_build_status']=='unverified':
                        try:self.verify();built=True
                        except Exception as e:status='environment_error';reason=type(e).__name__;stop=True;break
                    break
                if built:status='build_failed';reason='external_build_failed';break
                if force_finish:status='stalled';reason='legal_finish_not_returned';stop=True;break
                stagnant=stagnant+1 if before==tree_hash(self.context.repo) and not new_evidence else 0
                if stagnant>=self.stagnation:force_finish=True
                if not calls:items.append({'role':'user','content':'Return an actual declared tool call or finish; prose does not complete the run.'})
            current=self.state.current(tree_hash(self.context.repo))
            if stop or current['current_build_status']=='success' or self.context.mode!='development' or self.builds>=self.max_builds:break
            if status=='completed' and current['current_build_status']=='unverified':break
        if status=='budget_exhausted' and tree_hash(self.context.repo)!=self.initial_hash and self.state.current(tree_hash(self.context.repo))['current_build_status']=='unverified':
            try:
                feedback=self.verify()
                self.events.append({'origin':'controller_budget_closure','tool':'check_build_result','result':feedback})
            except Exception as exc:
                self.events.append({'origin':'controller_budget_closure','event':'validation_error','error':type(exc).__name__})
        final=inventory(self.context.repo);changed=sorted(n for n in set(final)|set(self.initial) if final.get(n)!=self.initial.get(n))
        result={'case_id':self.context.case_id,'mode':self.context.mode,'model_status':status,
                'candidate_status':'modified' if changed else 'unchanged','changed_paths':changed,'candidate_hash':tree_hash(self.context.repo),
                'initial_hash':self.initial_hash,'build_status':self.state.current(tree_hash(self.context.repo))['current_build_status'] if changed or self.builds else 'unverified',
                'stop_reason':reason,'build_attempts':self.builds,'elapsed_seconds':round(time.monotonic()-start,3),'worktree':str(self.context.repo)}
        result['retrieval_policy']=self.retrieval_closed or {'status':'open'}
        if status=='budget_exhausted':
            result['closure']={'origin':'controller','reason':reason,'candidate_preserved':True,
                               'build_status':result['build_status'],'summary':'Model budget exhausted; saved current candidate and available validation evidence. No model finish or repair success is implied.'}
        self.context.output.mkdir(parents=True,exist_ok=True)
        for name,value in [('case-result.json',result),('evidence-state.json',self.state.current(tree_hash(self.context.repo))),('trajectory.json',self.events)]:
            (self.context.output/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        return result
