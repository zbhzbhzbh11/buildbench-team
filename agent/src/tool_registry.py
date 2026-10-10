"""Shared action contract. Only read actions may be batched in formal mode."""
from __future__ import annotations
from .diagnosis_contract import FAILURE_STAGES

READ_ONLY = {'list_files', 'read_file', 'search_text', 'read_log_window', 'search_knowledge'}
MUTATIONS = {'apply_edits'}


def obj(properties, required=()):
    return {'type':'object', 'properties':properties, 'required':list(required), 'additionalProperties':False}


def gap_schema():
    text={'type':'string','minLength':1,'maxLength':1200}
    target=obj({'tool':{'type':'string','enum':['read_file','read_log_window','search_text','search_knowledge']},
        'path':text,'query':text,'pattern':text,'stage':text,
        **{k:{'type':'integer','minimum':0 if k=='offset' else 1,'maximum':10000000} for k in ('offset','limit','start','count')}},['tool'])
    return obj({'id':{'type':'string','minLength':1,'maxLength':40},'question':text,'target':target,
        'expected_discriminator':text,'status':{'type':'string','enum':['open','answered','contradicted','still_open','unavailable']},
        'resolution':{'type':'string','maxLength':1200}},['id','question','target','expected_discriminator','status'])


def diagnosis_schema():
    string={'type':'string','maxLength':4000}
    strings={'type':'array','items':string,'maxItems':50}
    citation=obj({'path':string,'sha256':{'type':'string','minLength':64,'maxLength':64},
        'offset':{'type':'integer','minimum':0},'end_offset':{'type':'integer','minimum':0}},['path','sha256'])
    plan=obj({'changes':{'type':'array','minItems':1,'maxItems':32,'items':obj({
        'kind':{'type':'string','enum':['edit','replace','create']},'path':string,'sha256':string,
        'old_text':{'type':'string','maxLength':65536},'mechanism':string},['path','mechanism'])},
        'behavior_change':string,'expected_effect':string,'risks':string,'unresolved':strings},
        ['changes','behavior_change','expected_effect','risks','unresolved'])
    return obj({'stage':{'type':'string','enum':list(FAILURE_STAGES)},'log_lines':{'type':'array','items':{'type':'integer'},'maxItems':100},
        'hypothesis':string,'supporting_evidence':strings,'opposing_evidence':strings,'missing_information':strings,
        'next_step':string,'source_evidence':{'type':'array','items':citation,'maxItems':50},
        'hypothesis_status':{'type':'string','enum':['suspected','supported','contradicted']},
        'next_action':{'type':'string','enum':['fill_gap','candidate','finish']},
        'gaps':{'type':'array','items':gap_schema(),'maxItems':3},'candidate_plan':plan},
        ['stage','log_lines','hypothesis','supporting_evidence','opposing_evidence','missing_information','next_step'])


def specs():
    string = {'type':'string'}
    integer = {'type':'integer'}
    strings = {'type':'array', 'items':string}
    edit = obj({'kind':{'type':'string','enum':['replace','edit','create']}, 'path':string,
        'reason':string, 'expected_sha256':string, 'content':string, 'old_text':string,
        'new_text':string, 'executable':{'type':'boolean'}}, ['kind','path','reason'])
    diagnosis = diagnosis_schema()
    evidence=obj({'gap_id':{'type':'string','minLength':1,'maxLength':40},
        'reason':{'type':'string','minLength':1,'maxLength':1200},'new_gap':gap_schema()},['gap_id','reason'])
    definitions = [
        ('list_files', 'Page permitted paths. offset counts paths; limit <=200.',
             obj({'prefix':string,'offset':integer,'limit':integer})),
        ('read_file', 'Read current UTF-8 source by Unicode character offset, default limit 8192, maximum 65536. Returns sha256 and pagination. Full replace requires all pages at one hash.',
             obj({'path':string,'offset':integer,'limit':integer,'evidence':evidence},['path'])),
        ('search_text', 'Find exact literal symbols in current source. This does not establish full file coverage.',
             obj({'query':string,'pattern':string,'evidence':evidence},['query'])),
        ('read_log_window', 'Read initial immutable build log by physical line number; count <=100.',
             obj({'start':integer,'count':integer,'evidence':evidence},['start'])),
        ('record_diagnosis', 'Record short causal judgment with current model-visible source/log citations; hypothesis_status never verifies a root cause. next_action fill_gap requires <=3 exact tool targets and discriminators; candidate requires a plan with current old_text, mechanism, effect, risk and build questions. Legacy fields remain accepted.',
             obj({'diagnosis':diagnosis},['diagnosis'])),
        ('search_knowledge', 'Use only for a concrete knowledge gap, after current evidence. Conditional bounded retrieval may return no matches; untrusted reference only.',
             obj({'query':string,'stage':string,'limit':integer,'evidence':evidence},['query'])),
        ('apply_edits', 'One transaction of justified edits. kind edit: unique observed old_text/new_text and expected_sha256; replace: fully observed current file content and expected_sha256; create: new permitted text content with reason. No shell, test bypass, binary or rename.',
             obj({'edits':{'type':'array','items':edit},'diagnosis':diagnosis},['edits'])),
        ('finish', 'End ALONE with candidate summary or missing evidence. Never asserts target build success.',
             obj({'message':string}))]
    return [{'name':name,'description':description,'parameters':schema} for name,description,schema in definitions]
