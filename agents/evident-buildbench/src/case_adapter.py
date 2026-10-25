import json, pathlib, re
from dataclasses import dataclass

ALIASES={'amd64':'x86_64','x86_64':'x86_64','arm64':'aarch64','aarch64':'aarch64'}

def _checked_path(root,relative,directory=False,missing='invalid_workspace_path'):
    p=root/relative
    for a in (p,*p.parents):
        if a==root:break
        if a.is_symlink():raise ValueError('workspace_symlink')
    if not p.exists():raise ValueError(missing)
    if not p.resolve().is_relative_to(root):raise ValueError('invalid_workspace_path')
    if not (p.is_dir() if directory else p.is_file()):raise ValueError('invalid_workspace_path')
    return p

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
    input_format:str='case.json'
    @classmethod
    def load(cls,root,mode='competition'):
        root=pathlib.Path(root).resolve(strict=True)
        if mode not in ('competition','development'):raise ValueError('invalid_mode')
        legacy=root/'input/case.json'
        kind='case.json' if legacy.exists() or legacy.is_symlink() else 'task.json'
        meta=_checked_path(root,'input/'+kind,missing='missing_case_or_task')
        log=_checked_path(root,'input/initial-build.log',missing='missing_initial_log')
        repo=_checked_path(root,'work/repo',directory=True)
        output=_checked_path(root,'output',directory=True)
        try:c=json.loads(meta.read_text(encoding='utf-8'))
        except (ValueError,UnicodeError):raise ValueError('invalid_input_json') from None
        if not isinstance(c,dict):raise ValueError('invalid_input_object')
        cid=c.get('case_id','')
        pattern='[a-z0-9][a-z0-9._-]{0,127}' if kind=='task.json' else '[a-z0-9][a-z0-9-]*'
        if not isinstance(cid,str) or not re.fullmatch(pattern,cid):raise ValueError('invalid_case_id')
        if kind=='task.json':
            if c.get('schema_version')!='0.1':raise ValueError('unsupported_task_schema')
            # Map only the Runner's fixed logical paths into BB_WORKSPACE.
            if (c.get('worktree')!='/workspace/work/repo' or
                    c.get('initial_build_log')!='/workspace/input/initial-build.log'):
                raise ValueError('invalid_task_paths')
            src=tgt=version='unspecified'
        else:
            platform=c.get('platform',{})
            if not isinstance(platform,dict):raise ValueError('unsupported_architecture')
            try:src,tgt=ALIASES[platform['source_arch']],ALIASES[platform['target_arch']]
            except (KeyError,TypeError):raise ValueError('unsupported_architecture') from None
            release=c.get('release',{})
            if not isinstance(release,dict):raise ValueError('invalid_input_object')
            version=release.get('version','unspecified')
        if not log.read_bytes():raise ValueError('initial_log_empty')
        return cls(cid,version,src,tgt,repo,log,output,mode,c,kind)
