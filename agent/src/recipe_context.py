"""Literal recipe declarations with stage and branch context, never evaluation."""
import re
from pathlib import PurePosixPath


RPM_STAGES = {'%prep','%build','%install','%check','%generate_buildrequires',
              '%package','%description','%files','%changelog','%clean'}
MAKE_NAMES = {'rules','makefile','gnumakefile','makefile.am','makefile.in'}


def make_directive(line):
    escaped=False
    for index,char in enumerate(line):
        if char=='#' and not escaped:return line[:index].rstrip()
        escaped=not escaped if char=='\\' else False
    return line


def recipe_facts(path, text):
    name=PurePosixPath(path).name.lower()
    rpm=name.endswith('.spec')
    if not rpm and name not in MAKE_NAMES and not name.endswith(('.mk','.am')):
        return []
    facts=[]
    conditions=[]
    stage='preamble' if rpm else 'global'
    for number,raw in enumerate(text.splitlines(),1):
        line=raw.strip()
        if not line or line.startswith('#'):
            continue
        if rpm:
            if re.match(r'^%if(?:arch|narch|os|nos)?\b',line):
                conditions.append([line[:500]])
                continue
            if re.match(r'^%(?:else|elif)\b',line):
                if conditions:
                    branch=conditions[-1]
                    branch[-1]='%else of '+branch[-1]
                    if line!='%else':branch.append(line[:500])
                continue
            if line=='%endif':
                if conditions:
                    conditions.pop()
                continue
            keyword=line.split()[0]
            if keyword in RPM_STAGES:
                stage=keyword
                facts.append({'path':path,'line':number,'kind':'stage','stage':stage,
                              'conditions':[v for branch in conditions for v in branch][-16:],'value':line[:1024]})
                continue
            macro=re.match(r'^%(?:global|define)\s+(\S+)\s+(.*)',line)
            dependency=re.match(r'^(BuildRequires|Requires|Provides)\s*:\s*(.*)',line,re.I)
            if macro:
                kind,key,value='macro',macro[1],macro[2]
            elif dependency:
                kind,key,value='dependency_declaration',dependency[1],dependency[2]
            elif stage in {'%prep','%build','%install','%check','%generate_buildrequires'}:
                kind,key,value='command','',line
            else:
                continue
        else:
            control=make_directive(line)
            if not raw.startswith('\t') and re.match(r'^(?:ifeq|ifneq|ifdef|ifndef)\b',control):
                conditions.append([control[:500]])
                continue
            alternate=re.match(r'^else(?:\s+((?:ifeq|ifneq|ifdef|ifndef)\b.*))?$',control)
            if not raw.startswith('\t') and alternate:
                if conditions:
                    branch=conditions[-1]
                    branch[-1]='else of '+branch[-1]
                    if alternate[1]:branch.append(alternate[1][:500])
                continue
            if not raw.startswith('\t') and control=='endif':
                if conditions:
                    conditions.pop()
                continue
            variable=re.match(r'^(?:export\s+)?([\w.+-]+)\s*([:+?!]?=)\s*(.*)',line)
            target=re.match(r'^([\w./%+ -]+):(?!=)(.*)',line)
            if raw.startswith('\t'):
                kind,key,value='command','',line
            elif variable:
                kind,key,value='variable',variable[1],variable[2]+' '+variable[3]
            elif target:
                stage=target[1].strip()
                kind,key,value='target',stage,target[2].strip()
            else:
                continue
        facts.append({'path':path,'line':number,'kind':kind,'name':key,'value':value[:1024],
                      'stage':stage,'conditions':[v for branch in conditions for v in branch][-16:],
                      'interpretation':'literal declaration; branches, macros and commands not evaluated'})
    return facts
