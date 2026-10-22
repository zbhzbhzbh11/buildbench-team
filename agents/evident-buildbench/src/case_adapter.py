import hashlib, json, pathlib, re
from dataclasses import dataclass
from .architecture import ALIASES, case_architectures, normalize_arch

@dataclass
class CaseContext:
    case_id:str
    dataset_version:str
    source_arch:str
    target_arch:str
    repo:pathlib.Path
    log:pathlib.Path
    output:pathlib.Path
    mode:str
    raw:dict
    @classmethod
    def load(cls,root,mode='competition'):
        root=pathlib.Path(root).resolve(strict=True)
        if mode not in ('competition','development'):raise ValueError('invalid_mode')
        metadata=root/'input/case.json'
        if not metadata.exists() and not metadata.is_symlink():metadata=root/'input/task.json'
        paths=[metadata,root/'input/initial-build.log',root/'work/repo',root/'output']
        for p in paths:
            if not p.exists() or p.is_symlink() or not p.resolve().is_relative_to(root):raise ValueError('invalid_workspace_path')
            for a in p.parents:
                if a==root:break
                if a.is_symlink():raise ValueError('workspace_symlink')
        c=json.loads(paths[0].read_text(encoding='utf-8-sig'));cid=c.get('case_id','')
        if not re.fullmatch('[a-z0-9][a-z0-9_-]*',cid):raise ValueError('invalid_case_id')
        if metadata.name=='task.json':
            from .file_tools import Files
            try:manifest=json.loads(Files(paths[2]).read('manifest.json')['content'])
            except OSError:raise ValueError('invalid_workspace_manifest') from None
            policy=manifest.get('patch_policy')
            if not isinstance(policy,dict) or any(not isinstance(policy.get(key),list) or any(not isinstance(x,str) or not x or '\\' in x or x.startswith('/') or '..' in pathlib.PurePosixPath(x).parts for x in policy[key]) for key in ('allowed_paths','forbidden_paths')):
                raise ValueError('invalid_patch_policy')
            c={**c,'workspace_layout':'starter_kit_task','package_type':manifest.get('package_type'),
               'build':manifest.get('build',{}),'patch_policy':policy,'asset_case_id':manifest.get('case_id')}
            src='unspecified';tgt=normalize_arch(c['build'].get('architecture'))
        else:
            src,tgt=case_architectures(c.get('platform',{}))
        external=c.get('external_round',{})
        reference=external.get('quality_feedback_ref')
        if reference is not None:
            def checked(relative, expected):
                rel=pathlib.PurePosixPath(relative)
                path=root/rel
                if (rel.is_absolute() or '..' in rel.parts or '\\' in relative or not rel.parts or rel.parts[0]!='input'
                        or path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root/'input')
                        or any(p.is_symlink() for p in path.parents if p!=root and p.is_relative_to(root))
                        or hashlib.sha256(path.read_bytes()).hexdigest()!=expected):
                    raise ValueError('independent_quality_evidence_identity_mismatch')
                return path
            payload=json.loads(checked(reference['path'],reference['sha256']).read_text(encoding='utf-8-sig'))
            if (external.get('feedback_source')!='local_development' or payload.get('schema')!='evident-independent-quality-input-v1'
                    or payload.get('feedback_source')!='local_development' or payload.get('case_id')!=cid
                    or payload.get('round')!=external['number'] or payload.get('prior_round')!=external['number']-1
                    or payload.get('candidate_hash')!=external['round_start_hash']
                    or payload.get('dsc_sha256')!=external['history'][-1]['feedback']['dsc_sha256']
                    or payload.get('review')!=external['history'][-1].get('quality_review')):
                raise ValueError('independent_quality_feedback_binding_mismatch')
            checked(payload['log_path'],payload['log_sha256'])
            external['quality_feedback']=payload
        if not paths[1].read_bytes():raise ValueError('initial_log_empty')
        return cls(cid,c.get('release',{}).get('version','unspecified'),src,tgt,paths[2],paths[1],paths[3],mode,c)
