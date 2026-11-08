"""Source preparation, formal Agent command, and source archive for a fresh R1 group.

There is no scheduler, model transport, financial ledger, claim or recovery API.
The caller owns the shared budget bridge and the actual Agent subprocess. This
module uses the current source/log preparation and DSC archive functions only.
"""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from tools.evident_eval import case_catalog as c, case_batch as b
from tools.evident_eval import hosted_round_native as native_round
from tools.evident_eval.hosted_round_driver import LinuxHostedExecutor


AGENT_SHA256='68ebc97972e40b67c882c2e24822793502c338448c0eede347176461735923a7'
NATIVE_SHA256='d94b208f74709e286d86d6fd0a6613fa1e0d760a51c200bbeb06bcaefd452bba'
ENTRYPOINT=['python','-m','src.release_061']
_PREPARATION_OVERLAY=None


def configure_preparation_overlay(reference):
    """Configure only this fresh hash-bound worker module, never the config."""
    global _PREPARATION_OVERLAY
    _PREPARATION_OVERLAY=deepcopy(reference)


def _native(config):
    c.need(config['agent']['zip']['sha256']==AGENT_SHA256 and config['agent']['entrypoint']==ENTRYPOINT,
           'old_route_current_release_061_required')
    reference=config['hosted_rounds']['native_module']
    c.need(reference['sha256']==NATIVE_SHA256,'old_route_current_source_preparation_required')
    native=native_round.load_archived_native(reference,config['allowed_roots'])
    if _PREPARATION_OVERLAY is not None:
        from types import ModuleType
        overlay_ref=deepcopy(_PREPARATION_OVERLAY)
        path=c.check_ref(overlay_ref,config['allowed_roots']);raw=path.read_bytes()
        c.need(b.ref(path)==overlay_ref,'old_route_preparation_overlay_changed')
        overlay=ModuleType('_old_route_bound_preparation_overlay');overlay.__file__=str(path)
        exec(compile(raw,str(path),'exec',dont_inherit=True),overlay.__dict__)
        c.need(callable(getattr(overlay,'install',None)),'old_route_preparation_overlay_interface')
        c.need(overlay.install(native) is native,'old_route_preparation_overlay_instance_changed')
        native._old_route_preparation_overlay=overlay_ref
    return native


def _request(config,case_id,freeze_sha256):
    c.need(isinstance(freeze_sha256,str) and len(freeze_sha256)==64
           and all(ch in '0123456789abcdef' for ch in freeze_sha256),'old_route_group_freeze_required')
    rows=[row for row in config['cases'] if row['case_id']==case_id]
    c.need(len(rows)==1 and config.get('agent_total_seconds')==1200,'old_route_frozen_case_or_time_changed')
    original=rows[0]['original_sha256']
    request=dict(schema='buildbench-validation-stage-request-v1',experiment_id=config['experiment_id'],
        freeze_sha256=freeze_sha256,case_id=case_id,round=1,stage='agent',original_sha256=original,
        input_candidate_sha256=original,previous_candidate=None,feedback=None,history=[],agent_total_seconds=1200)
    request['task_id']=c.digest(request)[:32]
    return request


def _inside(config,path):
    return native_round._inside(Path(path).absolute(),config['allowed_roots'])


def _not_started(directory):
    output=directory/'workspace/output'
    c.need(not any((output/name).exists() for name in ('process-intent.json','process-exit.json','agent-result.json'))
           and not (directory/'old-route-archive.json').exists(),'old_route_case_already_started')


def _load_preparation(config,preparation):
    reference=preparation['record']
    path=c.check_ref(reference,config['allowed_roots']);saved=c.read(path)
    c.need(b.ref(path)==reference and {k:v for k,v in preparation.items() if k!='record'}==saved,
           'old_route_preparation_changed')
    request=saved['request']
    c.need(saved.get('schema')=='buildbench-old-route-preparation-v1'
           and saved.get('preparation_overlay')==_PREPARATION_OVERLAY
           and saved.get('config_sha256')==c.digest(config)
           and request==_request(config,request['case_id'],request['freeze_sha256'])
           and path==_inside(config,saved['case_directory'])/'old-route-preparation.json'
           and Path(saved['workspace'])==path.parent/'workspace', 'old_route_preparation_binding_changed')
    return saved


def prepare(config,case_id,case_directory,*,freeze_sha256):
    """Prepare one pristine new R1, preserving current log excerpts/provenance.

    ``config`` is the caller's newly sealed group config, assembled from the
    current 81+119 source material rows. No older Case state is adopted. A
    repeated prepare is read-only and allowed only before actual Agent intent.
    """
    native=_native(config);request=_request(config,case_id,freeze_sha256)
    directory=_inside(config,case_directory);_not_started(directory)
    path=directory/'old-route-preparation.json'
    if path.exists():
        saved=c.read(c.plain(path));result={**saved,'record':b.ref(path)}
        _load_preparation(config,result)
        c.need(saved['request']==request,'old_route_existing_request_changed')
        native_round.verify_workspace(config,request,directory/'workspace',native_module=native)
        return result
    prepared=native_round.prepare_workspace(config,request,directory,native)
    native_round.verify_workspace(config,request,directory/'workspace',native_module=native)
    saved=dict(schema='buildbench-old-route-preparation-v1',config_sha256=c.digest(config),request=request,
        case_directory=str(directory),workspace=str(directory/'workspace'),preparation=prepared,
        native_module=deepcopy(config['hosted_rounds']['native_module']),agent_zip_sha256=AGENT_SHA256)
    if _PREPARATION_OVERLAY is not None:saved['preparation_overlay']=deepcopy(_PREPARATION_OVERLAY)
    b.once(path,saved)
    return {**saved,'record':b.ref(path)}


def prepare_all(config,group_directory,*,freeze_sha256):
    """Pure preparation for the complete caller-sealed fixed200 order."""
    ids=[row['case_id'] for row in config['cases']]
    c.need(len(ids)==len(set(ids))==200,'old_route_fixed200_required')
    root=_inside(config,group_directory)
    return [prepare(config,cid,root/'cases'/cid,freeze_sha256=freeze_sha256) for cid in ids]


def agent_command(config,preparation,*,base_url,token_file):
    """Return the formal command and minimal environment; never run it.

    The token is only stat-checked by the existing environment validator; its
    contents are never read here. ``base_url`` must be the caller's local shared
    budget bridge. The caller starts its own process group, writes exact process
    identity receipts, and enforces the Agent's 1200 seconds from process start.
    """
    saved=_load_preparation(config,preparation);native=_native(config)
    directory=Path(saved['case_directory']);_not_started(directory)
    native_round.verify_workspace(config,saved['request'],Path(saved['workspace']),native_module=native)
    executor=LinuxHostedExecutor(config,SimpleNamespace(simulation=False))
    c.need(executor.entrypoint==ENTRYPOINT,'old_route_formal_entrypoint_changed')
    session=dict(base_url=base_url,token_file=str(token_file))
    env=executor._env(Path(saved['workspace']),session)
    return dict(schema='buildbench-old-route-agent-command-v1',
        request=deepcopy(saved['request']),argv=[str(executor.python),'-B','-s',*ENTRYPOINT[1:]],
        cwd=str(executor.root),env=env,timeout_seconds=1200,agent_zip_sha256=AGENT_SHA256)


def archive(config,preparation,*,process_exit):
    """Archive the observed native delta, with no build or repair-success claim.

    Financial settlement is the caller's responsibility. This source receipt
    never implies settled billing, successful compilation, or website admission.
    An abnormal exit is retained even if a source candidate can be archived.
    """
    saved=_load_preparation(config,preparation);native=_native(config);request=saved['request']
    c.need(process_exit.get('task_id')==request['task_id']
           and process_exit.get('request_sha256')==c.digest(request)
           and type(process_exit.get('exit_code')) is int and type(process_exit.get('timed_out')) is bool,
           'old_route_process_exit_binding_changed')
    workspace=Path(saved['workspace']);directory=Path(saved['case_directory'])
    # Archive checks immutable inputs only: the source is expected to differ
    # after the Agent. Passing native_module would apply the prelaunch equality
    # gate. export_workspace below uses the same installed native overlay.
    native_round.verify_workspace(config,request,workspace)
    source_state=native.tree_state(workspace/'work/repo/input');tree_sha256=c.digest(source_state)
    path=directory/'old-route-archive.json'
    if path.exists():
        result=c.read(c.plain(path))
        c.need(result['request']==request and result['process_exit']==process_exit
               and result['source_tree_sha256']==tree_sha256,'old_route_existing_archive_changed')
        c.check_ref(result['agent_result'],config['allowed_roots'])
        if result['candidate'] is not None:c.check_ref(result['candidate']['archive'],config['allowed_roots'])
        return {**result,'record':b.ref(path)}
    agent_path=c.plain(workspace/'output/agent-result.json');agent=c.read(agent_path)
    c.need(agent.get('status') in ('completed','failed') and isinstance(agent.get('modified_paths'),list),
           'old_route_Agent_result_missing_or_invalid')
    candidate=native_round.export_workspace(config,request,workspace,directory/'export',native)
    actual=[] if candidate is None else candidate['changed_paths']
    c.need(sorted(agent['modified_paths'])==sorted(actual),'old_route_Agent_modified_paths_differ')
    normal=process_exit['exit_code']==0 and not process_exit['timed_out'] and agent['status']=='completed'
    status=('candidate_saved' if candidate else 'unchanged') if normal else (
        'timeout' if process_exit['timed_out'] else 'agent_error')
    result=dict(schema='buildbench-old-route-source-result-v1',request=deepcopy(request),
        process_exit=deepcopy(process_exit),agent_result=b.ref(agent_path),delivery_status=status,
        source_state='modified' if candidate else 'unchanged',source_tree_sha256=tree_sha256,
        candidate=candidate,repair_success=None,target_build='not_run',billing='caller_shared_authority_required')
    b.once(path,result)
    return {**result,'record':b.ref(path)}
