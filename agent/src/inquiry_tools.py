"""Formal diagnostic interfaces, kept separate from the repair loop."""
from .common import AgentError
from .inquiry_state import PROBES


def obj(properties, required=()):
    return {'type':'object','additionalProperties':False,'properties':properties,'required':list(required)}


def extend_specs(specs):
    text={'type':'string','minLength':1,'maxLength':4000}
    identity={'type':'string','minLength':1,'maxLength':80}
    ids={'type':'array','items':identity}
    probe=obj({'issue_id':identity,'question':text,'purpose':text},['purpose'])
    basis=obj({'issue_id':identity,'evidence_ids':ids,'explanation':text},['issue_id','evidence_ids','explanation'])
    issue_review=obj({'issue_id':identity,'issue_ids':ids,'disposition':{'enum':['addressed','downstream','unrelated','unresolved']},
                      'reason':text,'evidence_ids':ids},['disposition','reason','evidence_ids'])
    for spec in specs:
        fields=spec['parameters']['properties'];name=spec['name']
        if name in PROBES:
            fields['inquiry']=probe
            spec['description']+=' Optional inquiry: purpose plus issue_id and/or question. ID selects existing issue; question alone opens one. Both: question describes probe, no new issue.'
        elif name=='apply_edits':
            fields['basis']={'type':'array','items':basis}
            spec['description']+=' Supply basis (issue_id, actual evidence_ids, explanation) inline to bind the repair without an extra round. Legacy reasons remain accepted but require issue explanations during ready review.'
        elif name=='review_candidate':
            fields['issue_reviews']={'type':'array','items':issue_review}
            spec['description']+=' ready requires an evidence-backed disposition for every inquiry issue. Use issue_id or explicitly grouped issue_ids sharing the same explanation. Partial explanations accumulate at the same hash with insufficient_evidence; inspect_inquiry pages the rest.'
        elif name=='record_reasoning':fields['issue_id']=identity
    specs.extend([
        {'name':'inspect_relations','description':'Find lexical definitions, declarations, consumers and generator/template leads for a symbol or artifact filename. Missing generated output can be traced to inputs/rules without executing generators. Hints grant no edit authority; page next_offset.',
         'parameters':obj({'query':text,'relation':{'enum':['all','definition','reference','generator']},
            'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':200},'inquiry':probe},['query'])},
        {'name':'open_issue','description':'ALONE: select/create a concise diagnostic question, optional hypothesis and next discriminating probe. No semantic proof. Can instead create a question inline on a read.',
         'parameters':obj({'question':text,'hypothesis':text,'next_probe':text,'obligation_ids':ids},['question'])},
        {'name':'update_issue','description':'ALONE: retain a model judgment from actual visible evidence_ids. supported/contradicted need source/log receipts, not location or analysis hints. Explain the inference; source changes require rechecking.',
         'parameters':obj({'issue_id':identity,'status':{'enum':['open','evidence_needed','supported','contradicted','insufficient_evidence']},
            'explanation':text,'evidence_ids':ids,'hypothesis':text,'next_probe':text},['issue_id','status','explanation','evidence_ids'])},
        {'name':'inspect_inquiry','description':'Page all diagnostic questions, evidence IDs/provenance or patch rationale. Metadata grants no read/edit authority; reread hidden/stale raw evidence before current judgments. No total small inventory cap.',
         'parameters':obj({'view':{'enum':['issues','evidence','patches','probes','history']},'issue_id':identity,
            'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':100}})},
    ])
    return specs


def validate_current(state, evidence_ids, tools, visible_log_lines):
    for record in state.checked(evidence_ids):
        if record['kind']=='source':
            tools.validate_citations([{k:record[k] for k in ('path','sha256','offset','end_offset')}])
        elif record['line'] not in visible_log_lines:
            raise AgentError('inquiry_log_evidence_not_visible: read the initial log line again')


def review_packet(state):
    issues=state.inspect(limit=20)
    records={eid:{**record,'use':'current_visible_observation'} for eid,record in state.evidence.items()
             if record['kind'] in {'source','log'} and not record['stale'] and record['visible']}
    for patch in state.patches:
        for eid,record in patch['available_pre_edit_evidence'].items():
            if eid not in records:records[eid]={**record,'use':'historical_pre_edit'}
    available=sorted(records,key=lambda eid:records[eid]['kind']!='source')
    return {**state.summary(),'issues':issues['items'],'next_issue_offset':issues['next_offset'],
        'available_evidence_ids':available[:24],'evidence_ids_omitted':max(0,len(available)-24),
        'evidence_preview':[{k:records[eid][k] for k in ('id','kind','use','path','sha256','offset','end_offset','line') if k in records[eid]}
                            for eid in available[:12]],
        'historical_evidence_note':'Pre-edit receipts explain historical causes/diffs, never current source or edit authority.',
        'patch_basis_missing':sum(p['basis_missing'] for p in state.patches),
        'instruction':'Explain every issue for this candidate. Use inspect_inquiry to page missing questions/evidence; '
                      'addressed, downstream and unrelated are model judgments, not verified repairs.'}
