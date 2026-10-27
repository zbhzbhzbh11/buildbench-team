"""File-only publication handshake. This task may publish only scoring.json."""
import copy
import hashlib
import pathlib

from .identity import is_sha,timestamp
from .reporting import json_bytes
from .snapshot import atomic_write,strict_json

ENTRY_SCHEMAS={
    'materials':{'buildbench.shared-handoff.v1','buildbench.coverage-expansion.materials-entry.v1'},
    'runner':{'buildbench.shared-handoff.v1','buildbench-coverage-Runner-entry-v1'},
}


def _same_artifact(a,b,snapshot):
    return (isinstance(a,dict) and isinstance(b,dict) and isinstance(a.get('path'),str) and isinstance(b.get('path'),str)
            and is_sha(a.get('sha256')) and a['sha256']==b.get('sha256') and snapshot.resolve(a['path'])==snapshot.resolve(b['path']))


def read_final_entry(ref,role,snapshot,*,allow_published_release=False):
    value=snapshot.json(ref)
    result={'role':role,'status':'pending','version':None,'artifacts':[],'entry':ref,'origin':ref.get('origin',ref),'raw_entry':value}
    if not isinstance(value,dict) or not isinstance(value.get('schema'),str) or value['schema'] not in ENTRY_SCHEMAS.get(role,set()) or str(value.get('task','')).casefold()!=role:
        snapshot.issue('shared_entry_missing_or_unknown',ref.get('path'),role=role);return result
    status=value.get('status');version=value.get('version')
    if not isinstance(status,str) or status not in {'working','final','blocked'} or not isinstance(version,str) or not version:
        snapshot.issue('shared_entry_status_or_version_pending',ref.get('path'),role=role);return result
    try:timestamp(value.get('updated_at_utc',value.get('updated_at')))
    except (TypeError,ValueError):
        snapshot.issue('shared_entry_time_unknown',ref.get('path'),role=role);return result
    path=str(snapshot.resolve(ref['path']));actual=snapshot.files.get(path,{})
    result.update(status=status,version=version,updated_at=value.get('updated_at_utc',value.get('updated_at')),
                  entry={'path':path,'sha256':actual.get('sha256')},code_commit=value.get('code_commit'))
    # A producer can work on a new revision while explicitly retaining an
    # immutable prior final release. Only its named final files are consumed.
    if allow_published_release and role=='materials':
        preferred=value.get('preferred_scoring_material_release')
        versions=value.get('published_final_versions',[])
        if isinstance(preferred,dict) and isinstance(versions,list):
            selected=[v for v in versions if isinstance(v,dict) and v.get('status')=='final'
                      and v.get('release_id')==preferred.get('release_id') and _same_artifact(v.get('artifact'),preferred.get('artifact'),snapshot)]
            if len(selected)==1:
                release=selected[0]
                rows=[v for v in release.values() if isinstance(v,dict) and 'path' in v]
                if rows and all(isinstance(r.get('path'),str) and pathlib.Path(r['path']).is_absolute() and is_sha(r.get('sha256')) and snapshot.read(r) is not None for r in rows):
                    result.update(status='final',entry_status=status,entry_version=version,version=release['release_id'],
                                  adopted_release=release,artifacts=rows)
                    return result
                snapshot.issue('shared_final_release_unverified',path,role=role);result['status']='pending';return result
    if status!='final':return result
    artifacts=value.get('artifacts');rows=list(artifacts.values()) if isinstance(artifacts,dict) else artifacts
    if not isinstance(rows,list) or not rows:
        snapshot.issue('shared_final_artifacts_missing',path,role=role);result['status']='pending';return result
    refs=[]
    for artifact in rows:
        if not isinstance(artifact,dict) or not isinstance(artifact.get('path'),str) or not pathlib.Path(artifact['path']).is_absolute() or not is_sha(artifact.get('sha256')) or snapshot.read(artifact) is None:
            snapshot.issue('shared_final_artifact_unverified',path,role=role)
            result['status']='pending';return result
        refs.append(artifact)
    result['artifacts']=refs
    return result


def find_artifact(entry,schema,snapshot):
    if entry.get('status')!='final':return None
    matches={}
    for ref in entry['artifacts']:
        if not ref['path'].lower().endswith('.json'):continue
        value=snapshot.json(ref)
        if isinstance(value,dict) and value.get('schema')==schema:matches[(str(snapshot.resolve(ref['path'])),ref['sha256'])]=ref
    if len(matches)==1:return next(iter(matches.values()))
    if len(matches)>1:snapshot.issue('shared_artifact_schema_ambiguous',entry['entry']['path'],schema=schema)
    return None


def adopt_shared_inputs(config,snapshot):
    result=copy.deepcopy(config);adopted={};pending=[]
    shared=config.get('shared_handoffs')
    if not isinstance(shared,dict):return result,adopted,pending
    coverage=result['coverage']
    # Explicit shared-entry mode has no fallback to older direct producer paths.
    coverage.pop('material_handoff',None);coverage.pop('material_entry',None);coverage.pop('runner_publication',None)
    coverage['materials']=[]
    coverage['runner_final_pending']=True
    for role in ['materials','runner']:
        descriptor=shared.get(role)
        if not isinstance(descriptor,dict):descriptor={'path':str(pathlib.Path(config.get('handoff_directory','.'))/(role+'.json'))}
        entry=read_final_entry(descriptor,role,snapshot,allow_published_release=role=='materials');adopted[role]=entry
        if config.get('statistics_cutoff') and entry.get('updated_at') and timestamp(entry['updated_at'])>timestamp(config['statistics_cutoff']):
            entry['status']='pending';entry['artifacts']=[]
            snapshot.issue('shared_publication_after_cutoff',entry['entry']['path'],role=role)
        if entry.get('entry_status') in {'working','blocked'}:
            pending.append({'kind':role+'_new_revision','status':'待导入','reason':'new revision is '+entry['entry_status']+'; retained explicitly published final release '+entry['version'],
                            'entry':entry['entry'],'entry_version':entry.get('entry_version')})
        if entry['status']!='final':
            pending.append({'kind':role+'_shared_entry','status':'待导入','reason':'upstream '+entry['status']+'; only published final artifacts are consumed','entry':entry['entry'],'version':entry.get('version')});continue
        if role=='materials':
            v2=find_artifact(entry,'buildbench.material-case-catalog.v2',snapshot)
            v1=find_artifact(entry,'buildbench.material-handoff.v1',snapshot)
            if v2:coverage['material_entry']=entry
            elif v1:coverage['material_handoff']=v1
            else:pending.append({'kind':'materials_schema','status':'待导入','reason':'final entry has no supported published material catalog'})
        else:
            h=find_artifact(entry,'buildbench-runner-handoff-v1',snapshot)
            p=find_artifact(entry,'buildbench-runner-publication-v1',snapshot)
            check=find_artifact(entry,'buildbench-material-import-check-v1',snapshot)
            exports=[]
            for artifact in entry['artifacts']:
                if artifact['path'].lower().endswith('.json'):
                    doc=snapshot.json(artifact)
                    if isinstance(doc,dict) and doc.get('schema')=='buildbench-runner-export-v1':exports.append(artifact)
            result['runner_exports']=exports
            if h and p and check:coverage['runner_publication']={'handoff':h,'publication':p,'material_check':check}
            elif not exports:pending.append({'kind':'runner_final_export','status':'待导入','reason':'final entry lacks supported versioned export or publication contract'})
    if adopted.get('runner',{}).get('status')!='final':result['runner_exports']=[]
    return result,adopted,pending


def publish_scoring_entry(path,entry,archive_root):
    path=pathlib.Path(path)
    if path.name.casefold()!='scoring.json' or entry.get('task')!='scoring':raise ValueError('scoring_entry_only')
    if entry.get('status') not in {'working','final','blocked'} or not isinstance(entry.get('version'),str):raise ValueError('invalid_scoring_entry')
    timestamp(entry.get('updated_at_utc',entry.get('updated_at')))
    for artifact in entry.get('artifacts',[]):
        p=pathlib.Path(artifact['path'])
        if not p.is_absolute() or not is_sha(artifact.get('sha256')) or hashlib.sha256(p.read_bytes()).hexdigest()!=artifact['sha256']:raise ValueError('scoring_artifact_unverified')
    raw=json_bytes(entry);sha=hashlib.sha256(raw).hexdigest()
    archive=pathlib.Path(archive_root)/('scoring-entry-'+sha+'.json')
    atomic_write(archive,raw,immutable=True)
    atomic_write(path,raw)
    return {'path':str(path.resolve()),'sha256':sha,'archive':str(archive.resolve())}
