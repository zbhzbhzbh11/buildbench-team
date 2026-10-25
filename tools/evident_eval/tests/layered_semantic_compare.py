"""Strict I09 comparator. Raw values stay intact; only frozen time fields vary."""
import hashlib
import json
import math
from pathlib import Path

RULE_PATH=Path(__file__).parent/'fixtures/layered_acceptance/I09比较规则.json'
RULE_SHA256=hashlib.sha256(RULE_PATH.read_bytes()).hexdigest()
RULES=json.loads(RULE_PATH.read_text())
DECISION_PATH=RULE_PATH.with_name('I09-execution-decision-v4.json')
DECISION_SHA256=hashlib.sha256(DECISION_PATH.read_bytes()).hexdigest()
SEMANTIC_FIELDS=json.loads(DECISION_PATH.read_bytes())['semantic_fields']
FIELDS={'architecture','artifacts','elf','phases','functional_output','enosys','unexpected_crashes','directory','tar','resource_report',*SEMANTIC_FIELDS}
TAR_FIELDS=set(RULES['fixtures']['mkdir-symlink-tar']['tar_fields_equal'])|{'mtime'}
DIRECTORY_FIELDS=set(RULES['fixtures']['mkdir-symlink-tar']['directory_fields'])
RESOURCE_FIELDS=set(RULES['text']['allowed_differences']['resource_report'])


def validate(record):
    if not isinstance(record,dict) or set(record)!=FIELDS:raise ValueError('record_fields')
    if any(record[key]!=value for key,value in SEMANTIC_FIELDS.items()):raise ValueError('capture_policy_or_coverage')
    if record['architecture'] not in RULES['architectures']:raise ValueError('architecture')
    if set(record['artifacts'])!={'probe.o','probe'} or set(record['elf'])!={'probe.o','probe'}:raise ValueError('artifacts')
    for digest in record['artifacts'].values():
        if not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):raise ValueError('digest')
    for item in record['elf'].values():
        if set(item)!={'machine','type'} or any(type(v) is not int for v in item.values()):raise ValueError('elf_fields')
        if item['machine']!=RULES['architectures'][record['architecture']]['elf_machine']:raise ValueError('elf_machine')
    if record['elf']['probe.o']['type']!=1 or record['elf']['probe']['type']!=3:raise ValueError('elf_type')
    if set(record['phases'])!={'compile','link','program','crash'}:raise ValueError('phase_fields')
    for item in record['phases'].values():
        if set(item)!={'exit','signal'} or any(v is not None and type(v) is not int for v in item.values()):raise ValueError('outcome_fields')
    expected={'compile':{'exit':0,'signal':None},'link':{'exit':0,'signal':None},
              'program':{'exit':7,'signal':None},'crash':{'exit':None,'signal':11}}
    if record['phases']!=expected:raise ValueError('required_phase_outcome')
    if not isinstance(record['functional_output'],str):raise ValueError('functional_output')
    for key in ('enosys','unexpected_crashes'):
        if not isinstance(record[key],list) or any(not isinstance(x,str) for x in record[key]):raise ValueError(key)
        if record[key]:raise ValueError(key)
    for item in record['directory']:
        if set(item)!=DIRECTORY_FIELDS:raise ValueError('directory_fields')
    for item in record['tar']:
        if set(item)!=TAR_FIELDS:raise ValueError('tar_fields')
        if type(item['mtime']) not in (int,float) or not math.isfinite(item['mtime']):raise ValueError('tar_mtime')
    if set(record['resource_report'])!=RESOURCE_FIELDS:raise ValueError('resource_fields')
    for value in record['resource_report'].values():
        if type(value) not in (int,float) or not math.isfinite(value) or value<0:raise ValueError('resource_value')


def compare(left,right):
    allowed=[];differences=[]
    try:validate(left);validate(right)
    except (ValueError,TypeError,KeyError) as error:
        return dict(equal=False,rule_sha256=RULE_SHA256,decision_sha256=DECISION_SHA256,allowed_differences=[],differences=['parse_or_schema:'+str(error)])
    def walk(a,b,path=()):
        label='.'.join(map(str,path))
        if type(a) is not type(b):differences.append(label);return
        if isinstance(a,dict):
            if a.keys()!=b.keys():differences.append(label+':membership');return
            for key in a:walk(a[key],b[key],(*path,key))
        elif isinstance(a,list):
            if len(a)!=len(b):differences.append(label+':length');return
            for i,(x,y) in enumerate(zip(a,b)):walk(x,y,(*path,i))
        elif a!=b:
            if (len(path)==3 and path[0]=='tar' and path[2]=='mtime') or (len(path)==2 and path[0]=='resource_report' and path[1] in RESOURCE_FIELDS):allowed.append(label)
            else:differences.append(label)
    walk(left,right)
    return dict(equal=not differences,rule_sha256=RULE_SHA256,decision_sha256=DECISION_SHA256,allowed_differences=allowed,differences=differences)
