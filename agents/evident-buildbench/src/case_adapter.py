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
        paths=[root/'input/case.json',root/'input/initial-build.log',root/'work/repo',root/'output']
        for p in paths:
            if not p.exists() or p.is_symlink() or not p.resolve().is_relative_to(root):raise ValueError('invalid_workspace_path')
            for a in p.parents:
                if a==root:break
                if a.is_symlink():raise ValueError('workspace_symlink')
        c=json.loads(paths[0].read_text());cid=c.get('case_id','')
        if not re.fullmatch('[a-z0-9][a-z0-9_-]*',cid):raise ValueError('invalid_case_id')
        platform=c.get('platform',{})
        try:src,tgt=ALIASES[platform['source_arch']],ALIASES[platform['target_arch']]
        except KeyError:raise ValueError('unsupported_architecture')
        if not paths[1].read_bytes():raise ValueError('initial_log_empty')
        return cls(cid,c.get('release',{}).get('version','unspecified'),src,tgt,paths[2],paths[1],paths[3],mode,c)
