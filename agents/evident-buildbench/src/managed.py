"""Version 2 behavior within AutoRepairClient's single native repair loop."""
import json
import pathlib
from .file_tools import tree_hash
from .provider import parse_response,IncompleteResponse
from .runtime import TimeBudgetExceeded,activate
from .budget import BudgetExceeded
from .feedback import unavailable

CONTINUATION_TOOLS={'get_file_content_tool','search_files','query_dependencies','read_diagnostics','read_log'}
CANCELLED_REASONS={'user_stop','request_abandoned','agent_exited','superseded_round','superseded_candidate','activity_budget_exhausted'}


class ValidationStopped(RuntimeError):pass


def continuation(client,args):
    from .controller import PARAMETERS,valid_argument
    errors=[];data=None
    if args['tool_name'] not in CONTINUATION_TOOLS:errors.append('unsupported_continuation_tool')
    try:data=json.loads(args['arguments'])
    except ValueError:errors.append('invalid_next_action_json')
    if not args['reason'].strip():errors.append('continuation_reason_required')
    if 'invalid_next_action_json' not in errors and not isinstance(data,dict):errors.append('invalid_next_action_schema')
    if not errors:
        schema=PARAMETERS[args['tool_name']]
        if set(data)!=set(schema) or any(not valid_argument(value,schema[key]) for key,value in data.items()):
            errors.append('invalid_next_action_schema')
    if errors:
        return {'success':False,'error':errors[0],'errors':errors,'allowed_tools':sorted(CONTINUATION_TOOLS),
                'schema':PARAMETERS.get(args['tool_name']) if args['tool_name'] in CONTINUATION_TOOLS else None,
                'recovery':'Registration failed; existing source edits remain. Use an allowed read-only tool and a JSON object string within the original budget.'}
    if args['tool_name'] in ('query_dependencies','search_files') and not data.get('query','').strip():
        return {'success':False,'error':'specific_query_required'}
    if args['tool_name']=='get_file_content_tool':
        try:
            if not client.files.read_path(data['file_path']).is_file():raise ValueError('not_a_file')
        except (OSError,ValueError):return {'success':False,'error':'next_material_unavailable'}
    if args['tool_name']=='search_files':
        try:
            if not client.files.read_path(data['path']).exists():raise ValueError('missing_path')
        except (OSError,ValueError):return {'success':False,'error':'next_material_unavailable'}
    if args['tool_name']=='read_log' and not (1<=data['start']<=data['end'] and data['end']-data['start']<=2000):
        return {'success':False,'error':'invalid_next_action'}
    key=(tree_hash(client.context.repo),args['tool_name'],json.dumps(data,sort_keys=True))
    if key in client.used_continuations:return {'success':False,'error':'repeated_next_action_without_progress'}
    client.next_action={**args,'arguments':data};client.used_continuations.add(key)
    return {'success':True,'next_action':client.next_action,'executed':False}


def verify_v2(client):
    h=tree_hash(client.context.repo)
    if client.context.mode!='development':return unavailable(h)
    if client.validation_inflight:return {**unavailable(h),'reason':'validation_in_flight'}
    if client.builds>client.attempt_build_start:return client.state.feedback if client.state.feedback.get('candidate_hash')==h else unavailable(h)
    if client.builds>=client.max_builds:return {**unavailable(h),'reason':'build_attempt_limit'}
    client.validation_requests+=1
    previous=client.state.current(h)['feedback']
    operation='review' if previous.get('candidate_hash')==h and previous.get('review_pending_action') else 'validate'
    client.validation_inflight={'candidate_hash':h,'round':client.attempt,'operation':operation}
    try:
        feedback=client.backend.request(h,client.attempt,operation)
        client.state.update_feedback(feedback,h)
    except BaseException as error:
        client.validation_inflight.update(error_type=type(error).__name__,error_code=str(error)[:160])
        raise
    client.validation_receipts[h]=feedback;client.last_validation=feedback;client.validation_inflight=None
    if feedback.get('reason') in CANCELLED_REASONS:raise ValidationStopped(feedback['reason'])
    if feedback.get('target_build_started'):client.builds+=1
    client.validation_skip=feedback.get('reason') if feedback.get('reused') else None
    return feedback


def handoff_candidate(client):
    """Normal closeout only. Exceptions are recorded by the caller, never retried here."""
    client.time_budget.check()
    h=tree_hash(client.context.repo)
    def skip(reason):
        client.handoff_skipped_reason=reason
        client.events.append({'event':'candidate_handoff_skipped','attempt':client.attempt,'candidate_hash':h,'reason':reason})
    if client.context.mode!='development':skip('host_capability_unavailable');return
    if client.validation_inflight:skip('validation_in_flight');return
    current=client.state.current(h);feedback=current['feedback']
    if (feedback.get('status') in ('environment_error','timeout') or
        feedback.get('reason') in CANCELLED_REASONS):
        skip(feedback.get('reason') or feedback['status']);return
    if client.builds>client.attempt_build_start:skip('round_build_already_started');return
    if client.builds>=client.max_builds:skip('build_attempt_limit');return
    receipt=client.validation_receipts.get(h)
    if receipt is None and feedback.get('candidate_hash')==h:receipt=feedback
    review=bool(receipt and receipt.get('status')=='success' and receipt.get('review_pending_action'))
    if h==client.initial_hash:skip('unchanged');return
    if receipt and not review:
        client.state.update_feedback(receipt,h)
        skip({'candidate_rejected':'preflight_already_rejected','unverified':'validation_unverified'}.get(receipt.get('status'),'already_validated'));return
    client.handoff_skipped_reason=None
    client.events.append({'event':'candidate_handoff','attempt':client.attempt,'candidate_hash':h,
                          'operation':'review' if review else 'validate'})
    if review and client.state.feedback.get('candidate_hash')!=h:client.state.update_feedback(receipt,h)
    result=client.verify()
    client.events.append({'event':'candidate_handoff_result','attempt':client.attempt,'candidate_hash':h,
                          'status':result.get('status'),'target_build_started':result.get('target_build_started',False),
                          'reason':result.get('reason')})
    return result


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
    prompt+='Before any finish without a candidate, distinguish a concrete new obtainable fact from an unavailable fact or a repeated action. '
    prompt+='Register the former using continue_repair in the same response as finish; otherwise finish with the precise blocker. '
    prompt+='The next round executes a registered action before model analysis and supplies next_action_result; do not repeat it blindly. '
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
            'host_capabilities':client.host_capabilities,
            'validation_requests':client.validation_requests,'actual_builds':client.builds,
            'next_action':previous_action,'evidence':current,
            'round_review':{'last_edits':client.state.history[-6:],'last_feedback':current['feedback'],
                            'hypotheses_are_unconfirmed':True}},ensure_ascii=False)}]
        reminded=False;exhausted=False;empty_searches=0;search_guided=False;observations=set();stagnant=0;force_finish=False
        def guide(reason,message,turn):
            items.append({'role':'user','content':message})
            client.events.append({'event':'decision_guidance','reason':reason,'attempt':attempt,'turn':turn,
                                  'candidate_hash':tree_hash(client.context.repo),'message':message})
        try:
            client.time_budget.check()
            if previous_action:
                result=client.dispatch(previous_action['tool_name'],json.dumps(previous_action['arguments']))
                client.time_budget.check()
                client.events.append({'event':'next_action_executed','attempt':attempt,
                                      'action':previous_action,'result':result})
                context=json.loads(items[1]['content']);context['next_action_result']=result
                items[1]['content']=json.dumps(context,ensure_ascii=False)
            for turn in range(client.max_rounds+1):
                client.time_budget.check();force=force_finish or turn==client.max_rounds
                if not force and turn==ANALYSIS_CHECKPOINT_TURN and tree_hash(client.context.repo)==client.round_input_hash:
                    guide('analysis_checkpoint',CHECKPOINT_MESSAGE,turn)
                if force:items.append({'role':'user','content':'Ordinary tool budget exhausted. Only continue_repair registration and honest finish are allowed in this response. Register a concrete new read-only action for the next round if obtainable, then finish; otherwise finish with the blocker. No investigation, edit or build tool may execute now. An existing candidate will be handed to the original external validation after closeout ends.'})
                response=client.provider.request(items,specs(['finish','continue_repair'] if force else None),client.context.case_id)
                client.time_budget.check();calls=parse_response(response);items.extend(response['output'])
                client.events.append({'attempt':attempt,'turn':turn,'output':response['output']})
                finished=False;preflight_failed=False;new_evidence=False;before=tree_hash(client.context.repo)
                for call in calls:
                    client.time_budget.check()
                    call_hash=tree_hash(client.context.repo)
                    result=({'success':False,'error':'closeout_only_required'} if force and call['name'] not in ('finish','continue_repair')
                            else client.dispatch(call['name'],call['arguments']))
                    if not force and call['name'] in CONTINUATION_TOOLS and result.get('error')!='invalid_arguments':
                        # Ordinary observations count too: a known unavailable
                        # query must not buy another round on the same inputs.
                        data=json.loads(call['arguments'])
                        client.used_continuations.add((call_hash,call['name'],json.dumps(data,sort_keys=True)))
                    client.events.append({'attempt':attempt,'call_id':call['call_id'],'tool':call['name'],'result':result})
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
                if client.builds>client.attempt_build_start:break
                if force:client.events.append({'event':'closeout_complete','attempt':attempt})
                if finished or not calls:
                    if force:break
                    result=handoff_candidate(client)
                    if result is not None:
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
            if force:
                # Closeout cannot execute validation tools. Preserve the old
                # candidate handoff as a separate phase after it has ended.
                handoff_candidate(client)
        except TimeBudgetExceeded:
            status='time_budget_exhausted';reason='round_time_budget_exhausted';exhausted=True
            if client.validation_inflight:stop=True
        except BudgetExceeded:status='budget_exhausted';reason='model_budget_insufficient';stop=True
        except ValidationStopped as error:status='model_error';reason=str(error);stop=True
        except IncompleteResponse as error:status='model_error';reason=error.code;stop=True
        except Exception as error:status='model_error';reason=type(error).__name__;stop=True
        with activate(None):
            if exhausted or stop:
                client.handoff_skipped_reason=reason
                client.events.append({'event':'candidate_handoff_skipped','attempt':attempt,
                                      'candidate_hash':tree_hash(client.context.repo),'reason':reason})
            client._record_round(status)
            current=client.state.current(tree_hash(client.context.repo));feedback=current['feedback']
        if stop:break
        if current['current_build_status']=='success' and feedback.get('review_pending_action') and attempt<min(client.max_builds,3):
            client.next_action={'tool_name':'read_diagnostics','arguments':{},'reason':'Complete pending review of existing candidate without rebuilding'}
            continue
        if current['current_build_status']=='success' and not review_rejected(current):
            status='build_verified';reason='target_build_passed_review_pending_or_passed';break
        if feedback.get('status') in ('environment_error','timeout'):
            status='environment_error';reason=feedback['status'];break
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
