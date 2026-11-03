"""Canonical manifest write policy; source text cannot change these permissions."""
from copy import deepcopy
from fnmatch import fnmatchcase
from pathlib import PurePosixPath
from .common import AgentError


def validate_policy(value):
    if not isinstance(value,dict) or any(key not in value for key in ('allowed_paths','forbidden_paths')):
        raise AgentError('Invalid patch policy')
    for key in ('allowed_paths','forbidden_paths'):
        patterns=value[key]
        if not isinstance(patterns,list):raise AgentError('Invalid patch policy patterns')
        for pattern in patterns:
            if (not isinstance(pattern,str) or not pattern or '\\' in pattern or ':' in pattern or
                    any(ord(c)<32 for c in pattern) or PurePosixPath(pattern).is_absolute() or
                    any(p in ('.','..','') for p in pattern.split('/'))):
                raise AgentError('Invalid patch policy path')
    return {key:deepcopy(value[key]) for key in ('allowed_paths','forbidden_paths')}


def permits(policy,path):
    if policy is None:return True
    canonical=PurePosixPath(path).as_posix()
    return (any(fnmatchcase(canonical,p) for p in policy['allowed_paths']) and
            not any(fnmatchcase(canonical,p) for p in policy['forbidden_paths']))
