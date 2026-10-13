"""Shared action contract. Only read actions may be batched in formal mode."""
from __future__ import annotations
from .diagnosis_contract import FAILURE_STAGES

READ_ONLY = {'list_files', 'read_file', 'search_text', 'read_log_window', 'search_knowledge'}
MUTATIONS = {'apply_edits'}


def obj(properties, required=()):
    schema = {'type':'object', 'properties':properties, 'additionalProperties':False}
    if required:
        schema['required'] = list(required)
    return schema


def choices(values):
    # Enumerated JSON string values already enforce their type. Avoid repeating
    # a redundant type in every nested copy sent to the model.
    return {'enum':list(values)}


def gap_schema():
    text={'type':'string','minLength':1,'maxLength':1200}
    target=obj({'tool':choices(['list_files','read_file','read_log_window','search_text','search_knowledge']),
        'prefix':{'type':'string','maxLength':1200},'path':text,'query':text,'pattern':text,'stage':text,
        **{k:{'type':'integer','minimum':0 if k=='offset' else 1,
              'maximum':100 if k=='count' else 10000000} for k in ('offset','limit','start','count')}},['tool'])
    return obj({'id':{'type':'string','minLength':1,'maxLength':40},'question':text,'target':target,
        'expected_discriminator':text,'status':choices(['open','answered','contradicted','still_open','unavailable']),
        'resolution':{'type':'string','maxLength':1200}},['id','question','target','expected_discriminator','status'])


def diagnosis_schema():
    string={'type':'string','maxLength':4000}
    strings={'type':'array','items':string,'maxItems':50}
    citation=obj({'path':string,'sha256':{'type':'string','minLength':64,'maxLength':64},
        'offset':{'type':'integer','minimum':0},'end_offset':{'type':'integer','minimum':0}},['path','sha256'])
    plan=obj({'changes':{'type':'array','minItems':1,'maxItems':32,'items':obj({
        'kind':choices(['edit','replace','create']),'path':string,'sha256':string,
        'old_text':{'type':'string','maxLength':65536},'mechanism':string},['path','mechanism'])},
        'behavior_change':string,'expected_effect':string,'risks':string,'unresolved':strings},
        ['changes','behavior_change','expected_effect','risks','unresolved'])
    return obj({'stage':choices(FAILURE_STAGES),'log_lines':{'type':'array','items':{'type':'integer'},'maxItems':100},
        'hypothesis':string,'supporting_evidence':strings,'opposing_evidence':strings,'missing_information':strings,
        'next_step':string,'source_evidence':{'type':'array','items':citation,'maxItems':50},
        'hypothesis_status':choices(['suspected','supported','contradicted']),
        'next_action':choices(['fill_gap','candidate','finish']),
        'gaps':{'type':'array','items':gap_schema(),'maxItems':3},'candidate_plan':plan},
        ['stage','log_lines','hypothesis','supporting_evidence','opposing_evidence','missing_information','next_step'])


def specs():
    string = {'type':'string'}
    integer = {'type':'integer'}
    strings = {'type':'array', 'items':string}
    edit = obj({'kind':choices(['replace','edit','create']), 'path':string,
        'reason':string, 'expected_sha256':string, 'content':string, 'old_text':string,
        'new_text':string, 'executable':{'type':'boolean'}}, ['kind','path','reason'])
    diagnosis = diagnosis_schema()
    evidence=obj({'gap_id':{'type':'string','minLength':1,'maxLength':40},
        'reason':{'type':'string','minLength':1,'maxLength':1200},'new_gap':gap_schema()},['gap_id','reason'])
    definitions = [
        ('list_files', "List input/... by lexical prefix (omit/''=all); offset paths, limit<=200.",
             obj({'prefix':string,'offset':integer,'limit':integer,'evidence':evidence})),
        ('read_file', 'UTF-8 input/... by Unicode offset; limit<=65536 (default8192). Replace needs all pages at one sha256.',
             obj({'path':string,'offset':integer,'limit':integer,'evidence':evidence},['path'])),
        ('search_text', 'Literal UTF-8 query. pattern: glob/exact file/known directory[/] recursively. matched_files/searched_files(partial)/skipped_files counts. No full coverage.',
             obj({'query':string,'pattern':string,'evidence':evidence},['query'])),
        ('read_log_window', 'Immutable initial log by physical line; count<=100.',
             obj({'start':{'type':'integer','minimum':1},
                  'count':{'type':'integer','minimum':1,'maximum':100},'evidence':evidence},['start'])),
        ('record_diagnosis', 'ALONE: cited unverified judgment. fill_gap<=3 exact targets/discriminators; candidate: current old_text/mechanism/effect/risk/build questions. Legacy accepted.',
             obj({'diagnosis':diagnosis},['diagnosis'])),
        ('search_knowledge', 'Concrete gap after current evidence; untrusted references or no matches.',
             obj({'query':string,'stage':string,'limit':integer,'evidence':evidence},['query'])),
        ('apply_edits', 'ALONE: justified input/... transaction. edit: unique observed old_text/new_text + expected_sha256; replace: all current pages/hash; create: new text/reason. No shell/test bypass/binary/rename.',
             obj({'edits':{'type':'array','items':edit},'diagnosis':diagnosis},['edits'])),
        ('finish', 'ALONE: candidate/gaps; build unverified.',
             obj({'message':string}))]
    return [{'name':name,'description':description,'parameters':schema} for name,description,schema in definitions]
