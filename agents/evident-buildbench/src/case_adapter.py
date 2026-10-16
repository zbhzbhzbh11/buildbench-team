import json, pathlib, re
from dataclasses import dataclass
from .architectures import ALIASES,profile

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
    @property
    def target_profile(self):return profile(self.target_arch)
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
        c=json.loads(paths[0].read_text());cid=c.get('case_id','')
        if not re.fullmatch('[a-z0-9][a-z0-9_-]*',cid):raise ValueError('invalid_case_id')
        if metadata.name=='task.json':
            from .file_tools import Files
            try:manifest=json.loads(Files(paths[2]).read('manifest.json')['content'])
            except OSError:raise ValueError('invalid_workspace_manifest') from None
            policy=manifest.get('patch_policy')
            if not isinstance(policy,dict) or any(not isinstance(policy.get(key),list) or any(not isinstance(x,str) or not x or x.startswith('/') or '..' in pathlib.PurePosixPath(x).parts for x in policy[key]) for key in ('allowed_paths','forbidden_paths')):
                raise ValueError('invalid_patch_policy')
            c={**c,'workspace_layout':'starter_kit_task','package_type':manifest.get('package_type'),
               'build':manifest.get('build',{}),'patch_policy':policy,'asset_case_id':manifest.get('case_id')}
            platform={'target_arch':c['build'].get('architecture')};src='unspecified'
        else:platform=c.get('platform',{});src=None
        try:src=src or ALIASES[platform['source_arch']];tgt=ALIASES[platform['target_arch']]
        except KeyError:raise ValueError('unsupported_architecture')
        if not paths[1].read_bytes():raise ValueError('initial_log_empty')
        return cls(cid,c.get('release',{}).get('version','unspecified'),src,tgt,paths[2],paths[1],paths[3],mode,c)
