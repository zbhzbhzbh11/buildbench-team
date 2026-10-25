"""Bounded failure-scene retention. No build execution, cache upgrade or cleanup policy.

T5 supplies the actual return boundary. Mutable inputs remain investigation-only.
The quota object must be shared with diagnostics for the same scene.
"""
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import stat
import threading
import time
import uuid

MAX_SCENE = 2 * 1024**3
MAX_INPUTS = 256
CHUNK = 64 * 1024


@dataclass(frozen=True)
class RootMapping:
    logical: str
    source: str


@dataclass(frozen=True)
class Material:
    path: str
    role: str
    required: bool = True


class SceneBudget:
    def __init__(self, limit=MAX_SCENE, used=0):
        if type(limit) is not int or type(used) is not int or not 0 <= used <= limit <= MAX_SCENE:
            raise ValueError('invalid_shared_budget')
        self.limit, self.used = limit, used
        self._lock = threading.Lock()

    def consume(self, count):
        with self._lock:
            if count < 0 or self.used + count > self.limit:
                raise ValueError('scene_quota_exhausted')
            self.used += count


@dataclass
class WorkspaceView:
    roots: tuple
    materials: tuple
    destination: str
    guard: object = None
    launch: object = None
    budget: SceneBudget | None = None


def checkpoint(deadline, cancel):
    if cancel():
        raise InterruptedError('freeze_cancelled')
    if time.monotonic() >= deadline:
        raise TimeoutError('freeze_deadline')


def _parts(path):
    p = PurePosixPath(path)
    if not p.is_absolute() or '..' in p.parts or len(p.parts) > 256 or len(path) > 4096:
        raise ValueError('invalid_logical_path')
    return p


def _roots(roots):
    if not roots or len(roots) > 32:
        raise ValueError('root_mapping_limit')
    checked = []
    for root in roots:
        logical = _parts(root.logical)
        source = Path(root.source)
        if not source.is_absolute() or source.is_symlink() or not source.is_dir():
            raise ValueError('root_mapping_unverified')
        if any(logical == x[0] or logical in x[0].parents or x[0] in logical.parents for x in checked):
            raise ValueError('root_mapping_ambiguous')
        checked.append((logical, source))
    return checked


def _mount_kind(path):
    from .version_proof import mount_records
    matches = [(len(x['point']), x['kind']) for x in mount_records()
               if str(path) == x['point'] or str(path).startswith(x['point'].rstrip('/')+'/')]
    return max(matches)[1] if matches else None


def open_material(path, roots):
    """Resolve links in the declared process roots using no-follow directory FDs.

    Absolute links restart at logical process root, never the host root. Roots
    are trusted mappings; overlapping mappings are refused rather than guessed.
    No recursion or directory-tree fallback exists.
    """
    logical = _parts(path)
    links = []
    for _ in range(41):
        matches = [(a,b) for a,b in roots if logical == a or a in logical.parents]
        if len(matches) != 1:
            raise ValueError('root_mapping_missing_or_ambiguous')
        mapped, source = matches[0]
        if _mount_kind(source) in ('proc','sysfs','devtmpfs','devpts'):
            raise ValueError('virtual_filesystem_excluded')
        relative = logical.relative_to(mapped).parts
        if not relative:
            raise ValueError('directory_not_material')
        fd = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        restart = False
        try:
            for index, name in enumerate(relative):
                item = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISLNK(item.st_mode):
                    target = os.readlink(name, dir_fd=fd)
                    parent = mapped.joinpath(*relative[:index])
                    target_path = PurePosixPath(target)
                    target_path = target_path if target_path.is_absolute() else parent / target_path
                    # Normalize relative .. inside the process mapping, then remap.
                    parts=[]
                    for part in target_path.parts[1:]:
                        if part == '..':
                            if not parts: raise ValueError('link_escape')
                            parts.pop()
                        elif part != '.': parts.append(part)
                    logical = PurePosixPath('/', *parts, *relative[index+1:])
                    links.append({'path':str(parent/name), 'target':target})
                    restart = True
                    break
                if index < len(relative)-1:
                    next_fd = os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
                    os.close(fd)
                    fd = next_fd
                else:
                    if not stat.S_ISREG(item.st_mode):
                        raise ValueError('special_node_unsupported')
                    out = os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=fd)
                    observed = os.fstat(out)
                    if not stat.S_ISREG(observed.st_mode) or (observed.st_dev,observed.st_ino)!=(item.st_dev,item.st_ino):
                        os.close(out)
                        raise ValueError('input_changed_during_open')
                    return out, str(source.joinpath(*relative)), links
        finally:
            os.close(fd)
        if not restart:
            break
    raise ValueError('symlink_cycle_or_limit')


def _failure_value(failure, key, default=None):
    return failure.get(key, default) if isinstance(failure,dict) else getattr(failure,key,default)


def freeze_failure_scene(identity, failure, workspace, *, deadline, quota, cancel):
    """Copy only listed inputs; degrade exceptions and preserve all partial facts."""
    now = time.monotonic()
    receipt = dict(schema_version='failure-scene-v4', scene_id=uuid.uuid4().hex,
                   identity=dict(identity), failure_id=_failure_value(failure,'failure_id'),
                   context_id=_failure_value(failure,'context_id'),
                   command_ref=_failure_value(failure,'command_ref'), status='unavailable',
                   roots=[], materials=[], missing_materials=[], missing_context=[],
                   snapshot_complete=False, replay_context_complete=False, cache_eligible=False,
                   copied_bytes=0, termination_reason=None, started_monotonic=now)
    try:
        if type(deadline) not in (int,float) or not math.isfinite(deadline):
            raise ValueError('invalid_deadline')
        deadline = min(deadline, now+120)
        if type(quota) is not int or not 0 <= quota <= MAX_SCENE:
            raise ValueError('invalid_quota')
        checkpoint(deadline,cancel)
        roots = _roots(workspace.roots)
        from .version_proof import VersionGuard, _DirectLaunch
        guard=workspace.guard if type(workspace.guard) is VersionGuard else None
        if not 0 < len(workspace.materials) <= MAX_INPUTS:
            raise ValueError('material_count_limit')
        if len({x.path for x in workspace.materials}) != len(workspace.materials):
            raise ValueError('duplicate_material')
        budget = workspace.budget or SceneBudget(limit=quota)
        receipt['roots'] = [{'logical':str(a),'source':str(b),
                             'dev':b.stat().st_dev,'ino':b.stat().st_ino} for a,b in roots]
        destination = Path(workspace.destination).resolve()
        if any(destination==b.resolve() or b.resolve() in destination.parents for a,b in roots):
            raise ValueError('destination_inside_source')
        destination.mkdir(parents=True,exist_ok=True)
        scene = destination / receipt['scene_id']
        scene.mkdir()
        receipt['scene_root'] = str(scene)
        for index, material in enumerate(workspace.materials):
            fd = None
            copied = 0
            digest = None
            final = scene / ('%03d.blob' % index)
            try:
                checkpoint(deadline,cancel)
                fd, source, links = open_material(material.path,roots)
                initial = os.fstat(fd)
                digest = hashlib.sha256()
                with final.open('xb') as output:
                    while True:
                        checkpoint(deadline,cancel)
                        chunk = os.read(fd,CHUNK)
                        if not chunk: break
                        if receipt['copied_bytes']+len(chunk) > quota:
                            raise ValueError('scene_quota_exhausted')
                        budget.consume(len(chunk))
                        output.write(chunk)
                        copied += len(chunk)
                        receipt['copied_bytes'] += len(chunk)
                        digest.update(chunk)
                after = os.fstat(fd)
                signature = lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
                if signature(initial)!=signature(after) or copied!=initial.st_size:
                    raise ValueError('input_changed_during_freeze')
                # Re-read the fixed copy under the same active deadline, bounded.
                check = hashlib.sha256()
                with final.open('rb') as saved:
                    while True:
                        checkpoint(deadline,cancel)
                        chunk=saved.read(CHUNK)
                        if not chunk: break
                        check.update(chunk)
                if check.digest()!=digest.digest():
                    raise ValueError('fixed_copy_hash_mismatch')
                proof = {'input_version_status':'unconfirmed','reason':'input_version_unconfirmed','proof_refs':[]}
                if guard is not None:
                    proof=guard.fixed_copy_proof(material.path, source, initial, digest.hexdigest(),
                                                          str(final), receipt, deadline, cancel)
                receipt['materials'].append(dict(path=material.path,role=material.role,required=material.required,
                    source=source,links=links,sha256=digest.hexdigest(),bytes=copied,
                    fixed_copy=str(final),mode=stat.S_IMODE(initial.st_mode),**proof))
            except Exception as error:
                reason = 'input_disappeared_before_freeze' if isinstance(error,FileNotFoundError) else str(error)[:160]
                missing=dict(path=material.path,required=material.required,
                    reason=reason or type(error).__name__,partial_bytes=copied)
                if final.exists():
                    actual=final.stat().st_size
                    receipt['copied_bytes']+=actual-copied
                    missing.update(partial_copy=str(final),partial_bytes=actual,
                        partial_sha256=digest.hexdigest() if digest is not None and actual==copied else None)
                if guard is not None:
                    missing['initial_version_proof']=guard.missing_material_proof(material.path,receipt)
                receipt['missing_materials'].append(missing)
                if isinstance(error,(TimeoutError,InterruptedError)) or 'quota' in reason:
                    receipt['termination_reason']=reason
                    for unattempted in workspace.materials[index+1:]:
                        receipt['missing_materials'].append(dict(path=unattempted.path,required=unattempted.required,
                            reason='not_attempted_after_'+reason,partial_bytes=0))
                    break
            finally:
                if fd is not None: os.close(fd)
        # Final guard check is essential: a later file/copy can invalidate earlier proofs.
        if guard is not None:
            guard.finish_receipt(receipt,deadline,cancel)
        receipt['snapshot_complete'] = (not receipt['missing_materials'] and
            len(receipt['materials'])==len(workspace.materials))
        receipt['missing_context'] = ['descriptor_context_unknown','environment_incomplete',
                                      'namespace_unknown','required_input_closure_unknown']
        if type(workspace.launch) is _DirectLaunch:
            receipt['missing_context'] = workspace.launch.validate_scene(receipt)
            receipt['launch_context'] = workspace.launch.as_record()
        versions = bool(receipt['materials']) and all(
            type(x['required']) is bool and (x['required'] is False or x['input_version_status']=='confirmed')
            for x in receipt['materials'])
        receipt['replay_context_complete'] = receipt['snapshot_complete'] and versions and not receipt['missing_context']
        # This is eligibility for a new verified cache, never registration in old schema3.
        receipt['cache_eligible'] = receipt['replay_context_complete']
        receipt['status'] = 'retained' if receipt['snapshot_complete'] else 'partial' if receipt['materials'] or receipt['copied_bytes'] else 'unavailable'
        checkpoint(deadline,cancel)
        metadata=json.dumps(receipt,sort_keys=True,separators=(',',':')).encode()
        if len(metadata)>2*1024*1024:
            raise ValueError('scene_metadata_budget')
        reserved=len(metadata)+256  # final accounting fields/time, conservatively bounded
        if receipt['copied_bytes']+reserved>quota:
            raise ValueError('scene_quota_exhausted_by_metadata')
        budget.consume(reserved)
        receipt['metadata_reserved_bytes']=reserved
        receipt['shared_budget_used']=budget.used
        checkpoint(deadline,cancel)
    except Exception as error:
        receipt['termination_reason'] = str(error)[:160] or type(error).__name__
        receipt['snapshot_complete']=receipt['replay_context_complete']=receipt['cache_eligible']=False
        receipt['status']='partial' if receipt['materials'] or receipt['copied_bytes'] else 'unavailable'
    receipt['finished_monotonic']=time.monotonic()
    return receipt


def replay_permitted(receipt,*,contract=None):
    """Require an independently pinned contract; still verify saved bytes/isolation.

    Missing/serialized/caller dictionaries cannot authorize replay. The trusted
    adapter must re-register its reviewed policy, not trust receipt self-claims.
    """
    from .version_proof import _registered_policy, _contract_material_gaps
    try:
        policy=_registered_policy(contract)
        if not isinstance(receipt,dict) or _contract_material_gaps(contract,receipt.get('materials')):
            return False
        context=receipt.get('launch_context')
        if not isinstance(context,dict): return False
        expected=dict(registry_sha256=contract.registry_hash,policy_id=contract.name,
            authority_ref=policy['authority_ref'],template=policy['template'],argv=policy['argv'],
            cwd=policy['cwd'],environment=policy['env'],context_id=receipt.get('context_id'),
            command_ref=receipt.get('command_ref'),failure_ref=receipt.get('failure_id'),
            version_proof_ref=receipt.get('version_proof_ref'))
        if any(context.get(k)!=value for k,value in expected.items()): return False
        return (receipt.get('schema_version')=='failure-scene-v4'
            and receipt.get('snapshot_complete') is True and receipt.get('replay_context_complete') is True
            and receipt.get('cache_eligible') is True and not receipt.get('missing_context')
            and bool(receipt.get('materials')) and not context.get('context_gaps')
            and all(x.get('input_version_status')=='confirmed'
                    and x.get('proof_refs') and x.get('command_ref')==receipt.get('command_ref')
                    and x.get('failure_event_ref')==receipt.get('failure_id') for x in receipt['materials']))
    except (ValueError,TypeError,KeyError):
        return False


def preserve_outcome(build, freeze, cleanup):
    """Optional outer-hook helper. The original build exception wins every time."""
    result = {'outcome':None,'scene':None,'freeze_error':None}
    try:
        result['outcome']=build()
    except BaseException:
        try:
            try: freeze()
            except Exception: pass
        finally:
            try: cleanup()
            except Exception: pass
        raise
    try:
        try: result['scene']=freeze()
        except Exception as error: result['freeze_error']=type(error).__name__+': '+str(error)[:160]
    finally:
        cleanup()
    return result
