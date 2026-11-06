"""Source-only admission for website R1. No build recipe or paid execution."""
import collections
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tarfile

from . import case_catalog as c,case_batch as b

SCHEMA='buildbench-website-r1-inputs-v1'
LOG_RULE='explicit5_anchor_first5_last40_context3_head40_tail60_line512_v3'
ERROR=re.compile(rb'error:|fatal|FAILED|undefined reference|No such file|Error [1-9]|not found',re.I)
EXPLICIT_ERROR=re.compile(rb'\berror:|fatal error:|\bFailure\b|\[\s*FAILED\s*\]|undefined reference',re.I)


def source_name(value):
    c.need(isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~:-]*',value)
        and not re.match(r'^[A-Za-z]:',value),'unsafe_source_name')
    return value


def _lines(path,hasher,expected_bytes=None):
    with path.open('rb') as stream:
        number=0;offset=0
        while True:
            piece=stream.readline(65536)
            if not piece:break
            number+=1;start=offset;prefix=piece[:512];suffix=piece[-200:];hit=None;explicit=None;carry=b'';length=0
            while piece:
                c.need(expected_bytes is None or offset+len(piece)<=expected_bytes,'log_stream_size_exceeded')
                hasher.update(piece);offset+=len(piece);length+=len(piece)
                match=ERROR.search(carry+piece)
                if match and hit is None:
                    combined=carry+piece;hit=combined[max(0,match.start()-120):match.end()+240]
                strong=EXPLICIT_ERROR.search(carry+piece)
                if strong and explicit is None:
                    combined=carry+piece;explicit=combined[max(0,strong.start()-120):strong.end()+240]
                carry=piece[-256:];suffix=piece[-200:]
                if piece.endswith(b'\n'):break
                piece=stream.readline(65536)
            signal=explicit or hit
            text=prefix if length<=512 else ((prefix[:120]+b' [line excerpt] '+signal[:300]) if signal else prefix[:300])+b' ... '+suffix[-80:]
            yield dict(line=number,start_byte=start,end_byte=offset,text=text.decode('utf-8',errors='replace').rstrip(),
                error=signal is not None,explicit_error=explicit is not None,truncated=length>512)


def prepare_log(path,destination,*,threshold=8*1024*1024,limit=262144,full_entry=None,expected_original_bytes=None):
    path=c.plain(Path(path).absolute());destination=c.plain(Path(destination).absolute())
    before=path.stat();hasher=hashlib.sha256();head=[];tail=collections.deque(maxlen=60);previous=collections.deque(maxlen=3)
    c.need(expected_original_bytes is None or before.st_size==expected_original_bytes,'log_original_size_changed')
    first=[];explicit=[];explicit_lines=[];last=collections.deque(maxlen=40);pending=[];count=0;truncated=0;matches=0;first_explicit_line=None
    for row in _lines(path,hasher,expected_original_bytes):
        count=row['line'];truncated+=row['truncated']
        if len(head)<40:head.append(row)
        tail.append(row)
        for item in pending:item[0].append(row);item[1]-=1
        pending=[item for item in pending if item[1]>0]
        if row['error']:
            matches+=1;group=[*previous,row];last.append(group)
            if len(first)<5:first.append(group)
            if row['explicit_error'] and len(explicit)<5:
                explicit.append(group);explicit_lines.append(row['line'])
                if first_explicit_line is None:first_explicit_line=row['line']
            pending.append([group,3])
        previous.append(row)
    c.need(before.st_size>0 and (path.stat().st_size,path.stat().st_mtime_ns)==(before.st_size,before.st_mtime_ns),'log_empty_or_changed')
    original=dict(path=str(path),bytes=before.st_size,sha256=hasher.hexdigest())
    excerpted=before.st_size>threshold
    selected={row['line']:row for group in [head,list(tail),*first,*last,*explicit] for row in group}
    priority={row['line'] for group in explicit for row in group}
    # The unchanged frozen Agent selects first five and last forty signals.
    # Put explicit-error context first so weak historical signals cannot hide it.
    ordered=sorted(priority)+sorted(set(selected)-priority)
    rows=[selected[key] for key in ordered]
    if excerpted:
        header='Original log (complete retained): '+(full_entry or str(path))+'\nSHA256: '+original['sha256']+'\nExcerpt rule: '+LOG_RULE+'\nOrder: explicit-error contexts first; remaining contexts chronological; prefixes are original line numbers.\n'
        rendered=[]
        for row in rows:
            if row['line'] in explicit_lines:
                rendered.append('Original explicit error: context for line '+str(row['line'])+' (excerpt marker only; no diagnosis).')
            rendered.append(str(row['line'])+': '+row['text'])
        raw=(header+'\n'.join(rendered)+'\n').encode()
        c.need(len(raw)<=limit,'log_excerpt_limit_exceeded')
    else:raw=None  # Full original logs are copied and checked in bounded chunks.
    destination.parent.mkdir(parents=True,exist_ok=True)
    if not excerpted:
        if not destination.exists():
            with path.open('rb') as incoming,destination.open('xb') as output:
                shutil.copyfileobj(incoming,output,length=1048576)
        c.need(destination.stat().st_size==original['bytes'] and c.sha(destination)==original['sha256'],
            'prepared_log_changed')
        c.need((path.stat().st_size,path.stat().st_mtime_ns)==(before.st_size,before.st_mtime_ns),'log_changed_during_copy')
    elif destination.exists():c.need(destination.read_bytes()==raw,'prepared_log_changed')
    else:
        with destination.open('xb') as stream:stream.write(raw)
    return dict(schema='buildbench-r1-log-input-v1',original=original,Agent_input=b.ref(destination),
        excerpted=excerpted,rule=LOG_RULE if excerpted else 'original_bytes',threshold=threshold,
        total_lines=count,error_match_found=bool(matches),error_matches=matches,truncated_lines=truncated,
        first_explicit_error_original_line=first_explicit_line,
        explicit_signal_original_lines=explicit_lines,
        explicit_error_definition=EXPLICIT_ERROR.pattern.decode(),
        selection_order='explicit_contexts_then_chronological' if excerpted else 'original_bytes',
        ranges=[{k:row[k] for k in ('line','start_byte','end_byte','truncated')} for row in rows] if excerpted else [],
        uncertainty=None if matches else 'No error pattern found; head and tail retained; no root cause inferred.')


def verify_source(row,roots):
    source=row['source'];archive=c.check_ref(source['original_source_archive'],roots)
    metadata=c.read(c.check_ref(source['public_case_metadata'],roots));cid=row['case_id']
    c.need(metadata['case_id']==cid and metadata['package']['name']==row['package']['name']
        and metadata['package']['version']==row['package']['version'],'Case_identity_mismatch')
    expected={source_name(item['filename']):item for item in source['files']}
    c.need(len(expected)==len(source['files']),'duplicate_source_file')
    actual={};dsc=None
    with tarfile.open(archive,'r:') as bundle:
        for item in bundle:
            c.need(item.isfile() and not item.issym() and not item.islnk() and not item.sparse,'source_member_not_regular')
            c.need(item.name.startswith('input/'),'source_member_outside_input')
            name=source_name(item.name[6:]);c.need(name in expected and name not in actual,'source_member_set_mismatch')
            ref=expected[name];c.need(item.size==ref['bytes'],'source_member_size_mismatch')
            with bundle.extractfile(item) as stream:
                if name.endswith('.dsc'):data=stream.read();digest=hashlib.sha256(data).hexdigest();dsc=(name,data)
                else:digest=hashlib.file_digest(stream,'sha256').hexdigest()
            c.need(digest==ref['sha256']==ref['official_sha256'],'source_member_hash_mismatch')
            actual[name]=dict(bytes=item.size,sha256=digest,mode=item.mode,type='regular')
    c.need(set(actual)==set(expected) and sum(name.endswith('.dsc') for name in actual)==1,'exactly_one_DSC_and_all_inputs_required')
    text=dsc[1].decode('utf-8-sig');fields={key:re.search('^'+key+r':\s*(.+)$',text,re.M) for key in ('Source','Version')}
    c.need(all(fields.values()) and fields['Source'][1].strip()==metadata['package']['name']
        and fields['Version'][1].strip()==metadata['package']['version'],'DSC_package_identity_mismatch')
    section=re.search(r'^Checksums-Sha256:\s*\n((?:[ \t].*\n?)+)',text,re.M);c.need(section is not None,'DSC_SHA256_section_required')
    refs=[]
    for line in section[1].splitlines():
        digest,size,name=line.split();source_name(name)
        c.need(name in actual and actual[name]['bytes']==int(size) and actual[name]['sha256']==digest,'DSC_attachment_mismatch')
        refs.append(name)
    c.need(bool(refs),'DSC_attachments_required')
    return dict(case_id=cid,metadata=metadata,source_archive=b.ref(archive),source_files=actual,
        dsc=dsc[0],DSC_references=refs,auxiliary_files=sorted(set(actual)-set(refs)-{dsc[0]}),
        filename_mapping=[dict(original=name,linux=name,windows_archive_member='input/'+name) for name in actual],
        native_extraction='not_yet_verified',local_buildconfig_required=False)


def import_catalog(path,roots):
    path=c.plain(Path(path).absolute());catalog=c.read(path)
    c.need(catalog.get('release_id')=='coverage-v3' and catalog.get('publication_state')=='final'
        and catalog.get('schema')=='buildbench.material-case-catalog.v2','coverage_v3_final_required')
    rows=catalog['cases'];ids=[row['case_id'] for row in rows]
    c.need(len(rows)==200 and len(set(ids))==200 and all(row['official_200_member'] is True for row in rows),'official_200_unique_required')
    baseline=catalog['baseline']['manifest'];manifest=c.read(c.check_ref(baseline,roots))
    cases=manifest['cases'];expected=[row['case_id'] for row in cases]
    c.need(ids==expected,'official_200_manifest_order_or_membership_mismatch')
    return catalog
