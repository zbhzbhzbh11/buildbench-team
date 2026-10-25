"""Required source audits precede advisory local checks, in separate copies."""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import hashlib
import json
import re
from .source import inventory, save

deadline = ContextVar('candidate_check_deadline', default=None)


def remaining_timeout(default):
    end = deadline.get()
    if end is None: return default
    left = end-time.monotonic()
    if left <= 0: raise TimeoutError('preflight_deadline')
    return min(default, left)


def check_candidate(repo, output, mandatory, optional=(), seconds=120):
    repo, output = Path(repo), Path(output); output.mkdir(parents=True, exist_ok=True)
    end = time.monotonic()+min(120, max(0,seconds)); token=deadline.set(end)
    checks=[]; exported=None; before=inventory(repo)
    status='ready'
    try:
        try:
            remaining_timeout(120)
            exported=mandatory()
            remaining_timeout(120)
            if inventory(repo)!=before: raise ValueError('candidate_identity_changed')
            checks.append(dict(name='source_audit',result='pass',disposition='proceed',check_scope='export_and_replay'))
        except (ValueError, OSError, TimeoutError, subprocess.SubprocessError) as error:
            reason=str(error)
            content=any(reason.startswith(x) for x in ('source_command_failed','clean_replay_',
                'roundtrip_','patch_sequence_','candidate_identity_changed','replayed_candidate_changed'))
            checks.append(dict(name='source_audit',result='fail' if content else 'unknown',disposition='block',reason=reason))
            status='candidate_rejected' if content else 'environment_error'
        if status=='ready':
            for check in optional:
                left=end-time.monotonic()-2
                if left<=0:
                    checks.append(dict(result='unknown',disposition='advise',reason='budget_insufficient'));continue
                with tempfile.TemporaryDirectory(dir=output) as temp:
                    copy=Path(temp)/'repo';shutil.copytree(repo,copy,symlinks=True)
                    # No writable links from optional copies into original material.
                    if any(p.is_symlink() for p in copy.rglob('*')):
                        result=dict(result='unknown',disposition='advise',reason='symlink_template_unsupported')
                    else:
                        try: result=check(copy,left)
                        except (OSError,ValueError,TimeoutError,subprocess.SubprocessError) as error:
                            result=dict(result='unknown',disposition='advise',reason=type(error).__name__)
                    checks.append(result)
                    if result.get('disposition')=='block': status='candidate_rejected';break
            if inventory(repo)!=before:
                status='candidate_rejected';checks.append(dict(result='fail',disposition='block',reason='candidate_identity_changed'))
    finally:
        deadline.reset(token)
    result=dict(status=status,checks=checks,export=exported,input_inventory=before)
    save(output/'checks.json', result)
    return result


def script_advice(changed_paths):
    # Executing package hooks requires an approved bounded template, never regex proof.
    return [dict(path=p,result='unknown',disposition='advise',check_scope='static_change_selection',
                 reason='matching_local_script_template_unavailable') for p in changed_paths
            if p.endswith(('Makefile.am','configure.ac','debian/rules'))]


def build_input_identity(repo):
    """Audited expanded tree plus patch payload; only proven patch preamble is ignored."""
    files=inventory(repo)
    for name,entry in files.items():
        if name.startswith('debian/patches/') and name!='debian/patches/series' and 'sha256' in entry:
            raw=(Path(repo)/name).read_bytes()
            start=re.search(rb'(?m)^(?:diff --git |--- [^\n]+\n\+\+\+ )',raw)
            if start:
                files[name]={**entry,'sha256':hashlib.sha256(raw[start.start():]).hexdigest()}
    return hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()


def entrypoint_risks(original, candidate, executed_paths=()):
    """Only host-attested direct consumer relationships can block a deleted input."""
    old,new=inventory(original),inventory(candidate)
    removed=set(old)-set(new)
    results=[]
    for path in removed:
        callers=[]
        for name in ('debian/rules','Makefile','Makefile.am'):
            file=Path(candidate)/name
            if file.is_file() and path in file.read_text(errors='replace'):callers.append(name)
        if callers:
            proven=path in executed_paths
            results.append(dict(path=path,callers=callers,result='fail' if proven else 'unknown',
                disposition='block' if proven else 'advise',reason='deleted_consumed_input',
                check_scope='literal consumer and host execution evidence' if proven else 'static relationship only'))
    return results
