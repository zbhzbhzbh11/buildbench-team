from .tool_history import GuidanceQueue, close_unexecuted, validate_tool_history, record_aborted_transaction
"""Version 2 behavior within AutoRepairClient's single native repair loop."""
import json
import pathlib
from .file_tools import tree_hash
from .provider import parse_response,IncompleteResponse
from .runtime import TimeBudgetExceeded,activate
from .budget import BudgetExceeded
from .feedback import unavailable


def continuation(client,args):
    from .controller import validate_arguments
    invalid=validate_arguments('continue_repair',args)
    if invalid:return invalid
    client.time_budget.check()
    allowed={'get_file_content_tool','search_files','query_dependencies','read_diagnostics','read_log'}
    try:data=json.loads(args['arguments'])
    except ValueError:return {'success':False,'error':'invalid_next_action'}
    if args['tool_name'] not in allowed or not args['reason'].strip():
        return {'success':False,'error':'concrete_next_action_required'}
    invalid=validate_arguments(args['tool_name'],data)
    if invalid:return invalid
    if args['tool_name'] in ('query_dependencies','search_files') and not data.get('query','').strip():
        return {'success':False,'error':'specific_query_required'}
    if args['tool_name']=='get_file_content_tool':
        try:client.files.read(data.get('file_path',''))
        except (OSError,ValueError):return {'success':False,'error':'next_material_unavailable'}
    key=(tree_hash(client.context.repo),args['tool_name'],json.dumps(data,sort_keys=True))
    if key in client.used_continuations:return {'success':False,'error':'repeated_next_action_without_progress'}
    client.next_action={**args,'arguments':data};client.used_continuations.add(key)
    return {'success':True,'next_action':client.next_action,'executed':False}


def verify_v2(client):
    h=tree_hash(client.context.repo)
    if client.context.mode!='development':return unavailable(h)
    if client.builds>client.attempt_build_start:return client.state.feedback if client.state.feedback.get('candidate_hash')==h else unavailable(h)
    if client.builds>=client.max_builds:return {**unavailable(h),'reason':'build_attempt_limit'}
    client.validation_requests+=1
    previous=client.state.current(h)['feedback']
    operation='review' if previous.get('candidate_hash')==h and previous.get('review_pending_action') else 'validate'
    client.before_validation(h)
    feedback=client.backend.request(h,client.attempt,operation)
    client.state.update_feedback(feedback,h)
    client.after_validation(feedback,h)
    if feedback.get('target_build_started'):client.builds+=1
    client.validation_skip=feedback.get('reason') if feedback.get('reused') else None
    return feedback


def review_rejected(current):
    return current.get('feedback',{}).get('patch_review',{}).get('status')=='rejected'


def run_managed(client):
    # A normal tool is synchronous. Only transport may survive a timeout; its
    # private bounded_call queue cannot write the repo or dispatch late output.
    from .controller import specs,CHECKPOINT_MESSAGE,ANALYSIS_CHECKPOINT_TURN,EMPTY_SEARCH_REMINDER,SEARCH_MESSAGE
    status='round_limit';reason='repair_round_limit'
    prompt=pathlib.Path(__file__).with_name('prompt.txt').read_text(encoding='utf-8')
    prompt+='\nDevelopment feedback-v2: Build status, patch review and acceptance are independent. '
    prompt+='Correct deterministic candidate rejection within this round. A real build ends this round; the next round receives its feedback. '
    prompt+='If no new candidate but a specific obtainable fact can change the repair, record continue_repair with that action, then finish. '
    prompt+='Do not restore a failed baseline and call it a fix. Query exact dependency files rather than assume a shared library exists. '
    prompt+='Do not delete required checks just to pass. Package inventories are static evidence, not installed-state evidence.\n'
    stop=False
    for attempt in range(1,min(client.max_builds,3)+1):
        client.time_budget.start_round(attempt);client.backend.round=attempt
        client.attempt=attempt;client.attempt_build_start=client.builds;client.attempt_event_start=len(client.events)
        client.round_input_hash=tree_hash(client.context.repo);previous_action=client.next_action;client.next_action=None
        client.provider.repair_round=attempt
        current=client.state.current(client.round_input_hash)
        items=[{'role':'system','content':prompt},{'role':'user','content':json.dumps({
            'case_id':client.context.case_id,'source_arch':client.context.source_arch,'target_arch':client.context.target_arch,
            'mode':client.context.mode,'build_attempt':attempt,'repair_round':attempt,
            'validation_requests':client.validation_requests,'actual_builds':client.builds,
            'next_action':previous_action,'evidence':current,
            'round_review':{'last_edits':client.state.history[-6:],'last_feedback':current['feedback'],
                            'hypotheses_are_unconfirmed':True}},ensure_ascii=False)}]
        reminded=False;exhausted=False;empty_searches=0;search_guided=False;observations=set();stagnant=0;force_finish=False
        guidance=GuidanceQueue()
        def guide(reason,message,turn,event_id=None):
            guidance.add(reason,message,turn,event_id)
            client.events.append({'event':'decision_guidance','reason':reason,'attempt':attempt,'turn':turn,
                                  'candidate_hash':tree_hash(client.context.repo),'message':message})
        try:
            for turn in range(client.max_rounds+1):
                client.time_budget.check();force=force_finish or turn==client.max_rounds
                if not force and turn==ANALYSIS_CHECKPOINT_TURN and tree_hash(client.context.repo)==client.round_input_hash:
                    guide('analysis_checkpoint',CHECKPOINT_MESSAGE,turn)
                if force:items.append({'role':'user','content':'Ordinary tool budget exhausted; only honest finish is allowed.'})
                guidance.flush(items,client.events,client.time_budget)
                response=client.provider.request(items,specs(['finish'] if force else None),client.context.case_id,force='finish' if force else None)
                client.time_budget.check();calls=parse_response(response);items.extend(response['output'])
                client.events.append({'attempt':attempt,'turn':turn,'output':response['output']})
                finished=False;preflight_failed=False;new_evidence=False;before=tree_hash(client.context.repo)
                for call in calls:
                    client.time_budget.check()
                    client.forced_finish=force
                    try:
                        result=({'success':False,'error':'finish_only_required'} if force and call['name']!='finish'
                                else client.dispatch(call['name'],call['arguments']))
                    except Exception as error:
                        record_aborted_transaction(items,calls,error,client.context.output);raise
                    client.events.append({'attempt':attempt,'call_id':call['call_id'],'tool':call['name'],'result':result})
                    if not force and client.investigation_checkpoint(call['name'],result):
                        guide('investigation_checkpoint','Name the missing evidence and switch to a concrete acquisition action. Read existing indexed logs first; query host capabilities before requesting retained-step diagnostics. Record a specific capability/material/budget gap if stopping.',turn,call['call_id'])
                    if call['name']=='search_files' and isinstance(result,dict) and isinstance(result.get('hits'),list):
                        empty_searches=0 if result['hits'] else empty_searches+1
                    elif isinstance(result,dict) and (result.get('complete') or result.get('changed')):empty_searches=0
                    if call['name'] not in ('finish','modify_file_tool','edit_file_tool','check_build_result') and not (isinstance(result,dict) and result.get('success') is False):
                        observation=json.dumps({'tool':call['name'],'result':result},sort_keys=True)
                        if observation not in observations:new_evidence=True;observations.add(observation)
                    items.append({'type':'function_call_output','call_id':call['call_id'],'output':json.dumps(result,ensure_ascii=False)})
                    if isinstance(result,dict) and result.get('status')=='candidate_rejected':preflight_failed=True
                    if isinstance(result,dict) and result.get('finish'):finished=True
                    if client.builds>client.attempt_build_start:break
                close_unexecuted(items,calls,'build_ends_round',client.events)
                guidance.flush(items,client.events,client.time_budget)
                if client.builds>client.attempt_build_start:break
                if finished:
                    current=client.state.current(tree_hash(client.context.repo))
                    modified=tree_hash(client.context.repo)!=client.round_input_hash
                    if (modified and current['current_build_status']!='success') or current['feedback'].get('review_pending_action'):
                        result=client.verify()
                        preflight_failed=result.get('status')=='candidate_rejected'
                        if preflight_failed and not reminded and not force:
                            items.append({'role':'user','content':'Candidate preflight rejected. Use its exact log/file evidence to correct it within the remaining round budget, then resubmit. '+json.dumps(result,ensure_ascii=False)})
                            reminded=True;continue
                    break
                if force:break
                stagnant=stagnant+1 if before==tree_hash(client.context.repo) and not new_evidence else 0
                if stagnant>=client.stagnation:force_finish=True
                if not force_finish and not search_guided and empty_searches>=EMPTY_SEARCH_REMINDER and tree_hash(client.context.repo)==client.round_input_hash:
                    guide('empty_search_streak',SEARCH_MESSAGE,turn+1);search_guided=True
        except TimeBudgetExceeded:
            status='time_budget_exhausted';reason='round_time_budget_exhausted';exhausted=True
        except BudgetExceeded:status='budget_exhausted';reason='model_budget_insufficient';stop=True
        except IncompleteResponse as error:status='model_error';reason=error.code;stop=True
        except Exception as error:status='model_error';reason=type(error).__name__;stop=True
        with activate(None):
            client._record_round(status)
            current=client.state.current(tree_hash(client.context.repo));feedback=current['feedback']
        if stop:break
        if current['current_build_status']=='success' and feedback.get('review_pending_action') and attempt<min(client.max_builds,3):
            client.next_action={'tool_name':'read_diagnostics','arguments':{},'reason':'Complete pending review of existing candidate without rebuilding'}
            continue
        if current['current_build_status']=='success' and not review_rejected(current):
            status='build_verified';reason='target_build_passed_review_pending_or_passed';break
        if current['current_build_status'] in ('environment_error','timeout'):
            status='environment_error';reason=current['current_build_status'];break
        if attempt==min(client.max_builds,3):status='round_limit';reason='repair_round_limit';break
        if client.builds>client.attempt_build_start or review_rejected(current):continue
        if client.next_action:continue
        if feedback.get('status')=='candidate_rejected' and feedback.get('candidate_hash')==tree_hash(client.context.repo):
            client.next_action={'tool_name':'log_anomaly_detection_tool','arguments':{},'reason':'Correct exact candidate preflight rejection'}
            continue
        status='completed' if not exhausted else status;reason='no_new_candidate' if not exhausted else reason;break
    with activate(None):
        client._record_round(status)
        return client._finalize(status,reason)
