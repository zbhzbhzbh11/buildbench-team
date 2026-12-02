"""One raw-selection pass, then a bounded spare-space omission index.

Uses the baseline's metadata, analysis/candidate slots, native groups and log
pinning. No file reads or model calls; current authority is still synchronized
by EvidenceContext.restrict_observations in the existing controller.
"""
from copy import deepcopy
import json
from .common import AgentError, digest, json_bytes
from .decision_evidence_selection import DecisionSelection, source_key
from .inquiry_state import covers


def source_covered(ref, visible):
    ranges=[]
    for old in visible:
        if old['path']!=ref['path'] or old['sha256']!=ref['sha256']:continue
        left=max(old['offset'],ref['offset'])
        right=min(old['offset']+len(old['content']),ref['offset']+len(ref['content']))
        if left<right and old['content'][left-old['offset']:right-old['offset']]==ref['content'][left-ref['offset']:right-ref['offset']]:
            ranges.append((left,right))
    return covers(ranges,ref['offset'],ref['offset']+len(ref['content']))


def log_key(row, scope):
    return (scope,row['line'],row.get('text',''),bool(row.get('truncated'))) if scope else None


def native_log_keys(items, scope):
    """Native log calls inherit this attempt's immutable log identity.

An explicit conflicting identity never inherits the scope; arbitrary tool/hint
outputs are not log calls. Exact text, line and truncation state must match.
"""
    names={i.get('call_id'):i.get('name') for i in items if i.get('type')=='function_call'}
    for item in items:
        for call in item.get('tool_calls',[]):
            names[call.get('id')]=call.get('function',{}).get('name')
    result=set()
    for position,item in enumerate(items):
        call_id=item.get('call_id') if item.get('type')=='function_call_output' else item.get('tool_call_id')
        if names.get(call_id) in ('search_log','read_log_window'):
            raw=item.get('output') if item.get('type')=='function_call_output' else item.get('content') if item.get('role')=='tool' else None
        elif item.get('role')=='user' and position and items[position-1].get('role')=='assistant':
            try:action=json.loads(items[position-1].get('content'))
            except (TypeError,ValueError):continue
            if not isinstance(action,dict) or action.get('action') not in ('search_log','read_log_window'):continue
            raw=item.get('content')
        else:continue
        try:data=json.loads(raw)
        except (TypeError,ValueError):continue
        if not isinstance(data,dict) or data.get('ok') is False:continue
        versions=[data[k] for k in ('failure_log_sha256','log_sha256','sha256') if k in data]
        if not scope or any(v!=scope for v in versions):continue
        rows=list(data.get('lines',[]))
        import re
        for line in data.get('text','').splitlines():
            match=re.match(r'^(\d+): (.*)',line)
            if match:rows.append({'line':int(match[1]),'text':match[2],
                                  'truncated':match[2].endswith(' [line truncated]')})
        result.update(log_key(row,scope) for row in rows if type(row.get('line')) is int)
    return result


def project_decision(context,byte_limit,recent_groups,patch_history,state):
    chunk=max(128,min(8192,byte_limit//8))
    sources=[]
    for (path,version),pieces in reversed(list(context.sources.items())):
        parts=[(left+i,text[i:i+chunk]) for left,text in pieces for i in range(0,len(text),chunk)]
        anchor=context.focus.get(path,(version,0,0))[1]
        sources.extend({'path':path,'sha256':version,'offset':left,'end_offset':left+len(text),'content':text}
                       for left,text in sorted(parts,key=lambda p:abs(p[0]-anchor)))
    modified=list(dict.fromkeys([*context.candidate.get('modified_paths',[]),
        *(r['path'] for r in context.candidate.get('changes',[]) if isinstance(r,dict) and isinstance(r.get('path'),str))]))
    selection=DecisionSelection({**(state or {}),'modified_paths':modified},sources,context.logs,
                                context.initial.get('failure_log_sha256'))
    if not selection.fallback and patch_history:
        patch_history=deepcopy(patch_history)
        paths={r['locator']['path'] for r in selection.references if r.get('focus_selected') and 'path' in r['locator']}
        patch_history['records'].sort(key=lambda r:bool(selection.active_ids.intersection(r.get('hypothesis_ids',[])) or
                                                       paths.intersection(r.get('paths',[]))))
    baseline,_,stats=context._project_legacy(byte_limit,recent_groups,patch_history)
    data=json.loads(baseline[0]['content']);items=baseline[1:]
    data['source_evidence']=[];data['log_evidence']=[]
    data['omitted_source_ranges']=len(sources);data['omitted_log_lines']=len(context.logs)
    history=[{'role':'user','content':''}]
    visible=[]
    for group in context.groups[-recent_groups:] if recent_groups else []:
        n=len(group['items'])
        if n and any(items[left:left+n]==group['items'] for left in range(len(items)-n+1)):
            for receipt in group['receipts']:
                visible.extend({**r,'end_offset':r['offset']+len(r['content'])} for r in context._receipt_sources(receipt))

    def size():
        history[0]['content']=json.dumps(data,ensure_ascii=False)
        return len(json_bytes(history+items))

    used=size()
    raw_cap=max(0,byte_limit-used)
    priority_cap=raw_cap//3
    priority_used=0
    scope=context.initial.get('failure_log_sha256')
    log_seen=native_log_keys(items,scope)
    native_logs={}
    for _,number,text,truncated in log_seen:
        if not truncated:native_logs.setdefault(number,set()).add(digest(text.encode()))

    def cost(value):
        return len(json.dumps(json.dumps(value,ensure_ascii=False),ensure_ascii=False).encode())+4

    def add_source(ref,priority=False):
        nonlocal used,priority_used
        if source_covered(ref,visible):return True
        amount=cost(ref)
        if used+amount>byte_limit or priority and priority_used+amount>priority_cap:return False
        data['source_evidence'].append(ref);visible.append(ref);used+=amount
        if priority:priority_used+=amount
        return True

    def add_log(row,priority=False):
        nonlocal used,priority_used
        key=log_key(row,scope)
        if key is not None and key in log_seen:return True
        amount=cost(row)
        if used+amount>byte_limit or priority and priority_used+amount>priority_cap:return False
        data['log_evidence'].append(deepcopy(row));used+=amount
        if key is not None:log_seen.add(key)
        if priority:priority_used+=amount
        return True

    # Keep the baseline error-log reservation independently of hypothesis rank.
    import re
    anchors=[r['line'] for r in context.initial.get('failure_summary',{}).get('candidates',[]) if type(r.get('line')) is int]
    initial_lines=set()
    for receipt in context.initial.get('log_windows',[]):
        initial_lines.update(int(n) for n in re.findall(r'(?m)^(\d+):',receipt.get('text','')))
    pin_used=0;pin_limit=min(4096,max(512,byte_limit//4))
    for number in sorted(initial_lines,key=lambda n:(min((abs(n-a) for a in anchors),default=0),n)):
        row=context.logs.get(number)
        if row is None or log_key(row,scope) in log_seen:continue
        if pin_used+cost(row)<=pin_limit and add_log(row):pin_used+=cost(row)
    priority_cap=max(0,byte_limit-used)//3
    by_key={source_key(r):r for r in sources}
    joint_costs=[]
    if not selection.fallback:
        for key in selection.order:
            if key[0]=='source':
                ref=by_key[key]
                joint_costs.append(0 if source_covered(ref,visible) else cost(ref))
            else:
                row=context.logs[key[1]]
                joint_costs.append(0 if log_key(row,scope) in log_seen else cost(row))
        # A singleton priority item under a tiny budget may replace a complete
        # recent fact without displaying a joint decision basis. In that case
        # keep the original order; this is a selector fallback, never a tool gate.
        if len(joint_costs)<2 or sum(sorted(joint_costs)[:2])>priority_cap:
            selection.fallback='insufficient_joint_priority_capacity'
    if not selection.fallback:
        for key in selection.order:
            if key[0]=='source':add_source(by_key[key],True)
            else:add_log(context.logs[key[1]],True)
    for ref in sources:add_source(ref)
    for row in reversed(list(context.logs.values())):add_log(row)
    data['log_evidence'].sort(key=lambda r:r['line'])
    logs=deepcopy(native_logs)
    for row in data['log_evidence']:
        if not row.get('truncated'):logs.setdefault(row['line'],set()).add(digest(row.get('text','').encode()))
    selection.finish(visible,logs)
    data['omitted_source_ranges']=sum(not source_covered(ref,visible) for ref in sources)
    shown={(r['line'],r.get('text',''),bool(r.get('truncated'))) for r in data['log_evidence']}
    data['omitted_log_lines']=sum((n,row.get('text',''),bool(row.get('truncated'))) not in shown and
        log_key(row,scope) not in log_seen for n,row in context.logs.items())
    raw_size=size()
    if raw_size>byte_limit:raise AgentError('evidence_projection_exceeds_limit')

    # At most four attempts to add complete missing locators; never evict raw.
    missing=[r for r in selection.references if r.get('focus_selected') and r['visibility']!='visible']
    index_limit=min(512,byte_limit//16,max(0,byte_limit-raw_size))
    index_count=0
    if missing and not selection.fallback:
        marker={'scope':'missing_locators_no_read_authority','references':[],
                'omitted_index_entries':len(missing)}
        for ref in missing[:4]:
            row={'id':ref['id'],**ref['locator'],'visibility':ref['visibility'],
                 **({'historical':True} if ref['historical'] else {})}
            marker['references'].append(row);marker['omitted_index_entries']-=1
            data['decision_evidence']=marker
            if size()-raw_size>index_limit:
                marker['references'].pop();marker['omitted_index_entries']+=1
            else:index_count+=1
        if not index_count:data.pop('decision_evidence',None)
    actual=size()
    if actual>byte_limit:raise AgentError('evidence_projection_exceeds_limit')
    audit=selection.audit(byte_limit,actual)
    overview=data.get('candidate_overview') or {}
    audit.update(projection_passes=1,priority_raw_bytes=priority_used,priority_raw_cap_bytes=priority_cap,
        joint_priority_min_bytes=sum(sorted(joint_costs)[:2]) if len(joint_costs)>=2 else None,
        raw_history_bytes=raw_size,index_bytes=actual-raw_size,index_limit_bytes=index_limit,
        missing_references=len(missing),indexed_missing_references=index_count,
        index_omitted_references=len(missing)-index_count,
        raw_source_bytes=sum(len(r['content'].encode()) for r in data['source_evidence']),
        raw_log_bytes=sum(len(r.get('text','').encode()) for r in data['log_evidence']),
        visible_edit_transactions=[r.get('transaction_id') for r in overview.get('edit_history',{}).get('records',[])],
        candidate_overview_visible=bool(overview),analysis_display=deepcopy(data['analysis_display']))
    audit['raw_units']=[{k:r[k] for k in ('path','sha256','offset','end_offset')} |
        {'kind':'source','selected':source_covered(r,visible),'scope':'observed_version',
         'reason':'bounded_reference_priority_or_legacy_fill' if source_key(r) in selection.order else 'legacy_fill'} for r in sources]
    audit['raw_units'].extend({'kind':'log','line':n,'selected':(n,r.get('text',''),bool(r.get('truncated'))) in shown or log_key(r,scope) in log_seen,
        'truncated':bool(r.get('truncated')),'reason':'legacy_pin_or_fill_or_bounded_reference'} for n,r in context.logs.items())
    stats.update(body_history_bytes=actual,source_ranges=len(data['source_evidence']),
        omitted_source_ranges=data['omitted_source_ranges'],omitted_log_lines=data['omitted_log_lines'],decision_selection=audit)
    return history+items,visible,stats
