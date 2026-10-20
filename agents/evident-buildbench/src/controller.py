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
from .knowledge import ArchitectureKnowledge
from .history import BuildHistory

PARAMETERS={
 'get_file_content_tool':{'file_path':'string'},
 'get_structure_of_files':{'path':'string'},
 'search_files':{'query':'string','path':'string'},
 'modify_file_tool':{'file_path':'string','new_content':'string','expected_hash':'string'},
 'log_anomaly_detection_tool':{},'read_log':{'start':'integer','end':'integer'},
 'dependency_constrain_tool':{},'arch_knowledge_search_tool':{'query':'string'},
 'arch_knowledge_read_tool':{'record_id':'string','start':'integer'},
 'history_case_tool':{'query_log':'string'},
 'check_build_result':{},'finish':{'summary':'string'}}
DESCRIPTIONS={
 'get_file_content_tool':'Read a full UTF8 file. Returns current hash for guarded full-file editing.',
 'get_structure_of_files':'List immediate directory entries; paths relative to source root.',
 'search_files':'Find literal text with file and line references, returns at most100 hits.',
 'modify_file_tool':'Replace entire existing file using full new_content and current expected_hash. Preserve checks and functionality. Blank content or suspicious large shrinkage is rejected; reread and provide the entire file.',
 'log_anomaly_detection_tool':'Latest complete build log reference plus line-numbered failure excerpts, not a full log.',
 'read_log':'Read exact original log lines by one-based inclusive range, up to2001 lines.',
 'dependency_constrain_tool':'Read Debian control, source format and ordered patch series. Already applied patches must not be applied twice.',
 'arch_knowledge_search_tool':'Search offline target/source architecture CSVs using exact errors, compiler options or API symbols. Returns bounded passages, architecture roles, sources and version hashes; unrelated queries may have no matches.',
 'arch_knowledge_read_tool':'Read up to 4000 characters of a returned architecture reference by its exact id, starting at a zero-based character offset. Follow next_start to continue.',
 'history_case_tool':'Search reviewed historical build diagnostics. Returns at most three bounded references, separated confirmed historical methods and unverified suggestions, source links, domain and applicability. Platform advice may be outside editable package scope. Current package identity and configured overlaps are excluded. Historical feedback never proves the current repair.',
 'check_build_result':'Ask configured external host to validate current hash. Competition returns unverified without build.',
 'finish':'End the current analysis/edit attempt with an honest summary. Without external evidence builds remain unverified.'}
def specs(names=None):
    return [{'type':'function','name':n,'description':DESCRIPTIONS[n],'parameters':{'type':'object','properties':{k:{'type':v} for k,v in a.items()},'required':list(a),'additionalProperties':False}} for n,a in PARAMETERS.items() if names is None or n in names]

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
    def _history_scope(self):
        # The repair model can edit Debian recipes; overlap guards must retain
        # the original source identity even if those files are renamed/deleted.
        raw=self.context.raw
        names=[]
        package=raw.get('package')
        if isinstance(package,str):names.append(package)
        elif isinstance(package,dict) and isinstance(package.get('name'),str):names.append(package['name'])
        try:
            details=metadata(self.files)
            if details.get('package'):names.append(details['package'])
            names += [line.split(':',1)[1].strip() for line in details.get('control','').split('\n') if line.startswith('Source:')]
        except (OSError,ValueError,UnicodeError):
            pass
        patches=raw.get('patch_ids',[])
        self.history_scope_error=not isinstance(patches,list) or any(not isinstance(p,str) for p in patches)
        return {'packages':tuple(sorted(set(n for n in names if n))),
                'source_urls':tuple(raw[k] for k in ('source_url','upstream_url') if isinstance(raw.get(k),str)),
                'patch_ids':tuple(patches) if not self.history_scope_error else ()}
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
                if type(v)!=({'string':str,'integer':int}[PARAMETERS[name][k]]):raise ValueError('invalid_type')
        except (ValueError,TypeError):return {'success':False,'error':'invalid_arguments','required':PARAMETERS.get(name)}
        try:
            if name=='get_file_content_tool':r=self.files.read(args['file_path'])
            elif name=='get_structure_of_files':r=self.files.list(args['path'])
            elif name=='search_files':r=self.files.search(**args)
            elif name=='modify_file_tool':
                r=self.files.replace(args['file_path'],args['new_content'],args['expected_hash']);self.state.edited(r,tree_hash(self.context.repo))
            elif name=='dependency_constrain_tool':r=metadata(self.files)
            elif name=='arch_knowledge_search_tool':
                r=self.knowledge.search(args['query'],self.context.target_arch,self.context.source_arch)
                self.state.knowledge=r['matches']
                r={**r,'query':args['query'][:12000],'candidate_hash':tree_hash(self.context.repo),
                   'feedback_log_path':self.state.feedback.get('log_path'),
                   'history_case_library':'separate_history_case_tool'}
            elif name=='arch_knowledge_read_tool':
                r=self.knowledge.read(args['record_id'],args['start'],self.context.target_arch,self.context.source_arch)
            elif name=='history_case_tool':
                if self.history_scope_error:raise ValueError('invalid_case_patch_ids')
                r=self.history_library.search(args['query_log'],**self.initial_history_scope)
                self.state.historical_knowledge=r['matches']
                r={**r,'query_log':args['query_log'][:12000],'candidate_hash':tree_hash(self.context.repo),
                   'feedback_log_path':self.state.feedback.get('log_path')}
            elif name in ('log_anomaly_detection_tool','read_log'):
                r=log_excerpt(self.state.feedback.get('log_path') or self.context.log,**args)
            elif name=='check_build_result':r=self.verify()
            else:r={'success':True,'finish':True,'summary':args['summary']}
            if name in ('dependency_constrain_tool','get_structure_of_files','search_files'):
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
                'mode':self.context.mode,'build_attempt':attempt,'evidence':self.state.current(tree_hash(self.context.repo))},ensure_ascii=False)}]
            stagnant=0;force_finish=False;observations=set()
            for turn in range(self.max_rounds+1):
                if turn==self.max_rounds:force_finish=True
                if force_finish:items.append({'role':'user','content':'No more evidence gathering in this attempt. You must now call finish with an honest summary. Only finish is available; do not repeat an earlier tool call.'})
                try:
                    response=self.provider.request(items,specs(['finish'] if force_finish else None),self.context.case_id,force='finish' if force_finish else None)
                    calls=parse_response(response)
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
        final=inventory(self.context.repo);changed=sorted(n for n in set(final)|set(self.initial) if final.get(n)!=self.initial.get(n))
        result={'case_id':self.context.case_id,'mode':self.context.mode,'model_status':status,
                'candidate_status':'modified' if changed else 'unchanged','changed_paths':changed,'candidate_hash':tree_hash(self.context.repo),
                'initial_hash':self.initial_hash,'build_status':self.state.current(tree_hash(self.context.repo))['current_build_status'] if changed or self.builds else 'unverified',
                'stop_reason':reason,'build_attempts':self.builds,'elapsed_seconds':round(time.monotonic()-start,3),'worktree':str(self.context.repo)}
        self.context.output.mkdir(parents=True,exist_ok=True)
        for name,value in [('case-result.json',result),('evidence-state.json',self.state.current(tree_hash(self.context.repo))),('trajectory.json',self.events)]:
            (self.context.output/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        return result
