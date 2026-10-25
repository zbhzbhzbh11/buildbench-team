"""Compatibility boundary for versioned, host-authorized diagnostic scenes.

Legacy step IDs remain references only. Neither an alias nor a receipt can
register an execution contract. Production starts with no synthetic contracts.
"""
import json
from pathlib import Path
from .source import sha
from .scene_freeze import replay_permitted

ALIASES={'link_inputs':'link_failure','crash_stack':'process_crash',
         'test_crash':'process_crash','link_failure':'link_failure','process_crash':'process_crash'}


class LayeredDiagnostics:
    def __init__(self,output,tools_root,environment,*,contracts=None,diagnostic_image=None,docker_host=None,capture_policy=None):
        self.output=Path(output);self.tools=Path(tools_root);self.environment=environment
        self.diagnostic_image=diagnostic_image;self.docker_host=docker_host or 'unix:///run/buildbench-official10/docker.sock'
        self.contracts=dict(contracts or {})
        self.capture_policy=None
        if capture_policy is not None:
            from .trace_strategy import capture_policy as named_policy
            if not isinstance(capture_policy,dict) or capture_policy!=named_policy(capture_policy.get('mode')):
                raise ValueError('capture_policy_mismatch')
            self.capture_policy=named_policy(capture_policy['mode'])
        self.scenes={};self.gaps={};self.requests={};self.results={};self.state={'runs':0,'cache':{}}

    def register(self,receipt):
        path=Path(receipt)
        if path.is_symlink() or path.stat().st_size>256*1024:raise ValueError('scene_receipt_unbounded')
        meta=json.loads(path.read_text())
        if meta.get('schema_version')!='failure-scene-v4':
            if meta.get('environment')!=self.environment:return
            for step in meta.get('steps',[]):
                key=str(meta.get('build_id','unknown'))+':'+str(step.get('step_id','unknown'))
                self.gaps[key]={'missing':['legacy_scene_read_only','failure_input_version_unconfirmed'],
                    'evidence_refs':[{'path':str(path),'sha256':sha(path)}]}
            return
        identity=meta.get('identity',{})
        if identity.get('environment_id',identity.get('environment'))!=self.environment:return
        key=str(meta.get('scene_id'))+':'+str(meta.get('failure_id'))
        self.scenes[key]=(path,meta,sha(path))

    def capabilities(self):
        gaps=dict(self.gaps);steps=[]
        for key,(path,meta,digest) in self.scenes.items():
            if self.capture_policy is not None:
                reason=('post_failure_detail_disabled' if not self.capture_policy['post_failure_detail_enabled'] else
                        'capture_policy_mismatch' if meta.get('identity',{}).get('capture_policy')!=self.capture_policy else None)
                if reason:
                    gaps[key]={'missing':[reason],'evidence_refs':[{'path':str(path),'sha256':digest}]}
                    continue
            contract=self.contracts.get(meta.get('command_ref'))
            if not replay_permitted(meta,contract=contract):
                gaps[key]={'missing':list(dict.fromkeys([*meta.get('missing_context',[]),
                    'trusted_replay_contract_or_failure_version_unavailable'])),
                    'scene_id':meta.get('scene_id'),'failure_id':meta.get('failure_id'),
                    'evidence_refs':[{'path':str(path),'sha256':digest}]}
            else:
                from .layered_replay import template
                try:kind,_,_,_=template(self,meta,verify_tools=False)
                except ValueError as error:gaps[key]={'missing':[str(error)]};continue
                steps.append(dict(step_id=key,scene_id=meta['scene_id'],failure_id=meta['failure_id'],kind=kind,
                    identity=meta['identity'],role=meta.get('failure',{}).get('role','unknown'),phase=meta.get('failure',{}).get('phase','unknown')))
        return dict(protocol='investigation-v1',status='available' if steps else 'unavailable',kinds=sorted({s['kind'] for s in steps}),steps=steps,
            reason=None if steps else 'matching_failure_scene_or_template_unavailable',unavailable_steps=gaps,
            real_diagnostic_runs=self.state['runs'],limit=2,remaining_diagnostic_runs=max(0,2-self.state['runs']),
            capture_policy=self.capture_policy,prerequisites=['trusted_failure_time_version','matching_root_mapping',
                'private_isolated_copy','finite_host_template','supported_target_architecture','remaining_activity_budget'])

    def request(self,request,remaining_seconds,cancel=lambda:False):
        identifier=request.get('diagnostic_request_id')
        fingerprint=json.dumps(request,sort_keys=True,separators=(',',':'))
        if identifier in self.requests and self.requests[identifier]!=fingerprint:
            raise ValueError('reused_diagnostic_request_identity')
        if identifier is not None:
            self.requests[identifier]=fingerprint
            if identifier in self.results:return self.results[identifier]
        key=request.get('step_id') or str(request.get('scene_id'))+':'+str(request.get('failure_id'))
        gap=self.capabilities()['unavailable_steps'].get(key,{})
        scene=self.scenes.get(key)
        meta=scene[1] if scene else {}
        failure=meta.get('failure',{})
        result=dict(status='unavailable',reason='matching_failure_scene_or_template_unavailable',
            reproduction_status='unknown',real_diagnostic_runs=0,cumulative_runs=self.state['runs'],
            cache_hit=False,evidence_refs=gap.get('evidence_refs',[]),missing=gap.get('missing',[]),
            kind=ALIASES.get(request.get('kind')),phase=failure.get('phase','unknown'),
            role=failure.get('role','unknown'),signal=failure.get('signal'))
        if cancel():result.update(status='cancelled',reason='request_cancelled')
        elif remaining_seconds<=180:result['reason']='budget_insufficient'
        elif request.get('kind') not in ALIASES:result['reason']='unsupported_kind'
        elif scene and request.get('expected_identity') is not None and request['expected_identity']!=meta.get('identity'):
            result['reason']='scene_identity_mismatch'
        elif scene and key not in self.capabilities()['unavailable_steps']:
            from .layered_replay import execute
            result['evidence_refs']=[{'path':str(scene[0]),'sha256':scene[2]}]
            # Legacy tool schema supplies a host-issued step_id. Bind it to the
            # registered scene; never accept an Agent-authored contract or role.
            bound={**request,'expected_identity':meta['identity']} if request.get('step_id') and 'expected_identity' not in request else request
            result=execute(self,scene,bound,remaining_seconds,cancel,result)
        if identifier is not None:self.results[identifier]=result
        return result
