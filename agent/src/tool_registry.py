"""Shared action contract. Only read actions may be batched in formal mode."""
from __future__ import annotations

READ_ONLY = {'list_files', 'read_file', 'search_text', 'read_log_window', 'search_knowledge'}
MUTATIONS = {'apply_edits'}


def obj(properties, required=()):
    return {'type':'object', 'properties':properties, 'required':list(required), 'additionalProperties':False}


def specs():
    string = {'type':'string'}
    integer = {'type':'integer'}
    strings = {'type':'array', 'items':string}
    edit = obj({'kind':{'type':'string','enum':['replace','edit','create']}, 'path':string,
        'reason':string, 'expected_sha256':string, 'content':string, 'old_text':string,
        'new_text':string, 'executable':{'type':'boolean'}}, ['kind','path','reason'])
    diagnosis = obj({'stage':string, 'log_lines':{'type':'array','items':integer}, 'hypothesis':string,
        'supporting_evidence':strings, 'opposing_evidence':strings, 'missing_information':strings,
        'next_step':string, 'source_evidence':{'type':'array','items':obj({'path':string,'sha256':string},['path','sha256'])}},
        ['stage','log_lines','hypothesis','supporting_evidence','opposing_evidence','missing_information','next_step'])
    definitions = [
        ('list_files', 'Page permitted paths. offset counts paths; limit <=200.',
             obj({'prefix':string,'offset':integer,'limit':integer})),
        ('read_file', 'Read current UTF-8 source by Unicode character offset, default limit 8192, maximum 65536. Returns sha256 and pagination. Full replace requires all pages at one hash.',
             obj({'path':string,'offset':integer,'limit':integer},['path'])),
        ('search_text', 'Find exact literal symbols in current source. This does not establish full file coverage.',
             obj({'query':string,'pattern':string},['query'])),
        ('read_log_window', 'Read initial immutable build log by physical line number; count <=100.',
             obj({'start':integer,'count':integer},['start'])),
        ('record_diagnosis', 'Record current failure stage, causal hypothesis, supporting/opposing evidence and next step. Source references must match observed current hashes.',
             obj({'diagnosis':diagnosis},['diagnosis'])),
        ('search_knowledge', 'Use only for a concrete knowledge gap, after current evidence. Conditional bounded retrieval may return no matches; untrusted reference only.',
             obj({'query':string,'stage':string,'limit':integer},['query'])),
        ('apply_edits', 'One transaction of justified edits. kind edit: unique observed old_text/new_text and expected_sha256; replace: fully observed current file content and expected_sha256; create: new permitted text content with reason. No shell, test bypass, binary or rename.',
             obj({'edits':{'type':'array','items':edit}},['edits'])),
        ('finish', 'End ALONE with candidate summary or missing evidence. Never asserts target build success.',
             obj({'message':string}))]
    return [{'name':name,'description':description,'parameters':schema} for name,description,schema in definitions]
