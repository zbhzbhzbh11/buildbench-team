"""Host-owned diagnostic templates. No shell or model-supplied commands."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
import uuid
from .source import save, sha


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def physical_bytes(root):
    total=0
    for directory, _, names in os.walk(root, followlinks=False):
        for name in names:
            try:info=(Path(directory)/name).lstat()
            except FileNotFoundError:continue
            if stat.S_ISREG(info.st_mode):total+=info.st_size
    return total


def local(root, relative):
    p = Path(relative)
    if p.is_absolute() or '..' in p.parts or not p.parts: raise ValueError('unsafe_material_path')
    result = Path(root)/p
    if any(x.is_symlink() for x in [result, *result.parents] if x != Path(root).parent):
        raise ValueError('material_symlink')
    if not result.resolve().is_relative_to(Path(root).resolve()): raise ValueError('path_escape')
    return result


def seal_manifest(manifest, scene):
    value = copy.deepcopy(manifest)
    names=[item['path'] for item in value['paths']]
    if len(names)!=len(set(names)) or any(a!=b and Path(a) in Path(b).parents for a in names for b in names):
        raise ValueError('ambiguous_path_roles')
    for item in value['paths']:
        if item['role'] not in ('immutable_input', 'mutable_work', 'diagnostic_output'):
            raise ValueError('unknown_path_role')
        path = local(scene, item['path'])
        item['sha256'] = sha(path) if path.is_file() else None
        item['bytes'] = path.stat().st_size if path.is_file() else 0
        if item['role'] != 'diagnostic_output' and not path.is_file(): raise ValueError('material_unavailable')
    value.pop('manifest_hash', None)
    value['manifest_hash'] = digest(value)
    return value


class DiagnosticHost:
    def __init__(self, output, environment, target, scene_limit=2*1024**3):
        self.output = Path(output); self.output.mkdir(parents=True, exist_ok=True)
        self.environment, self.target, self.scene_limit = environment, target, scene_limit
        self.templates, self.scenes = {}, {}
        self.lock = threading.RLock()
        self.state_path = self.output/'diagnostic-state.json'
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else dict(runs=0, cache={})

    @property
    def runs(self): return self.state['runs']

    def register_template(self, template_id, version, purpose, kind, executor):
        if purpose not in ('diagnostic', 'preflight'): raise ValueError('invalid_purpose')
        self.templates[kind] = dict(template_id=template_id, version=version, purpose=purpose, executor=executor)

    def register_scene(self, manifest, root):
        value = copy.deepcopy(manifest); recorded = value.pop('manifest_hash', None)
        if digest(value) != recorded: raise ValueError('manifest_identity_mismatch')
        if value['environment'] != self.environment or value['target'] != self.target:
            raise ValueError('environment_mismatch')
        if any(p.is_symlink() for p in Path(root).rglob('*')):raise ValueError('scene_symlink_unsupported')
        self.scenes[manifest['step_id']] = (copy.deepcopy(manifest), Path(root))

    def capabilities(self):
        supported = [k for k,v in self.templates.items() if v['purpose']=='diagnostic' and self.scenes]
        return dict(protocol='investigation-v1', kinds=supported, steps=list(self.scenes),
                    environment=self.environment, target=self.target,
                    status='available' if supported else 'unavailable',
                    reason=None if supported else 'matching_failure_scene_or_template_unavailable',
                    real_diagnostic_runs=self.runs, limit=2)

    def request(self, request, remaining_seconds):
        with self.lock: return self._request(request, remaining_seconds)

    def _request(self, request, remaining_seconds):
        started = time.monotonic()
        base = dict(status='unavailable', reproduction_status='unknown', real_diagnostic_runs=0,
                    cumulative_runs=self.runs, cache_hit=False)
        def reject(reason): return dict(base, reason=reason)
        kind = request.get('kind')
        if kind not in ('link_failure', 'test_crash'): return dict(base, status='unsupported', reason='unsupported_kind')
        if kind not in self.templates or request.get('step_id') not in self.scenes:
            return reject('material_or_template_unavailable')
        template = self.templates[kind]
        if template['purpose'] != 'diagnostic' or request.get('purpose', 'diagnostic') != template['purpose']:
            return reject('purpose_mismatch')
        manifest, root = self.scenes[request['step_id']]
        required = ('run_id','case_id','origin','candidate_hash','build_id','step_id','environment',
                    'target','manifest_hash','argv','cwd','tool_identity','paths')
        if any(k not in manifest for k in required): return reject('cache_identity_unknown')
        if request.get('candidate_hash', manifest['candidate_hash']) != manifest['candidate_hash']:
            return reject('context_mismatch')
        try:
            if seal_manifest(manifest, root)['manifest_hash'] != manifest['manifest_hash']:
                return reject('context_mismatch')
        except (OSError, ValueError): return reject('material_unavailable')
        config = dict(text_limit=16*1024**2, scene_limit=self.scene_limit, timeout=120, reserve=180)
        key = digest(dict(cache_key_version=1, manifest=manifest,
                          template={k:v for k,v in template.items() if k!='executor'}, config=config))
        cached = self.state['cache'].get(key)
        if cached:
            path = Path(cached['evidence_path'])
            files_ok=all(Path(e['path']).is_file() and sha(e['path'])==e['sha256'] for e in cached.get('evidence_files',[]))
            if files_ok and path.is_file() and sha(path) == cached['evidence_sha256']:
                return dict(cached, cache_hit=True, real_diagnostic_runs=0, cumulative_runs=self.runs)
        if self.runs >= 2: return reject('diagnostic_limit_reached')
        if remaining_seconds <= 180: return reject('budget_insufficient')
        # Snapshots, active copies and outputs all count against the per-case quota.
        existing = sum(p.stat().st_size for p in self.output.rglob('*') if p.is_file())
        size = sum(p.stat().st_size for p in root.rglob('*') if p.is_file())
        if existing+2*size > self.scene_limit: return reject('scene_quota_exceeded')
        request_id = uuid.uuid4().hex  # Path ownership is never delegated to the caller.
        out = self.output/request_id; out.mkdir()
        deadline = min(120, remaining_seconds-180)
        with tempfile.TemporaryDirectory(dir=out) as temp:
            scene = Path(temp)/'scene'; scene.mkdir()
            for item in manifest['paths']:
                source=local(root,item['path']); destination=local(scene,item['path'])
                destination.parent.mkdir(parents=True,exist_ok=True)
                if source.is_file():shutil.copy2(source,destination)
            if time.monotonic()-started >= deadline:return reject('budget_insufficient')
            self.state['runs'] += 1; save(self.state_path, self.state)
            limits = dict(config, seconds=max(0, deadline-(time.monotonic()-started)),
                          quota_root=self.output, output=out)
            try:
                result = template['executor'](scene, manifest, limits)
                if result.get('executed_spec_hash',digest(dict(argv=manifest['argv'],cwd=manifest['cwd'])))!=digest(dict(argv=manifest['argv'],cwd=manifest['cwd'])):
                    result=dict(status='execution_failed',reason='context_mismatch',reproduction_status='unknown')
                for item in manifest['paths']:
                    if item['role'] == 'immutable_input' and sha(local(scene, item['path'])) != item['sha256']:
                        result = dict(status='execution_failed', reason='context_mismatch', reproduction_status='unknown')
                declared = {x['path'] for x in manifest['paths']}
                if any(p.relative_to(scene).as_posix() not in declared for p in scene.rglob('*') if p.is_file()):
                    result = dict(status='execution_failed', reason='undeclared_output', reproduction_status='unknown')
            except Exception as exc:
                result = dict(status='execution_failed', reason=type(exc).__name__, reproduction_status='unknown')
            changes = []
            for item in manifest['paths']:
                path = local(scene, item['path'])
                if path.is_file() and sha(path) != item['sha256']:
                    changes.append(dict(path=item['path'], sha256=sha(path), bytes=path.stat().st_size))
        result.update(cache_hit=False, request_id=request_id, identity=manifest['manifest_hash'],
                      template_id=template['template_id'], template_version=template['version'], purpose='diagnostic',
                      real_diagnostic_runs=1, cumulative_runs=self.runs, changes=changes,
                      elapsed_seconds=round(time.monotonic()-started, 4))
        result['evidence_files']=[dict(path=str(p),sha256=sha(p)) for p in out.rglob('*') if p.is_file()]
        evidence = out/'result.json'; save(evidence, result)
        result.update(evidence_path=str(evidence), evidence_sha256=sha(evidence))
        if result['status'] == 'observed': self.state['cache'][key] = result
        save(self.state_path, self.state)
        return result


def run_bounded(argv, cwd, limits, cancel=lambda:False):
    """Trusted host templates only. Callers must supply an OS isolation boundary.

    This is also used directly by explicitly trusted offline synthetic processes;
    it does not claim to sandbox arbitrary package scripts on its own.
    """
    if os.name != 'posix': raise ValueError('posix_executor_required')
    import selectors
    import resource
    started = time.monotonic(); observed = 0; kept = 0; truncated = False
    output = Path(limits['output']); output.mkdir(parents=True, exist_ok=True)
    def resource_limits():
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_AS, (8*1024**3, 8*1024**3))
        resource.setrlimit(resource.RLIMIT_FSIZE, (limits['scene_limit'], limits['scene_limit']))
        if hasattr(os, 'sched_getaffinity'):
            allowed = sorted(os.sched_getaffinity(0)); os.sched_setaffinity(0, set(allowed[:2]))
    proc = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={'PATH':'/usr/bin:/bin', 'LANG':'C.UTF-8'},
                            start_new_session=True, preexec_fn=resource_limits)
    status, reason = 'observed', None
    selector = selectors.DefaultSelector()
    for stream in (proc.stdout, proc.stderr):
        os.set_blocking(stream.fileno(), False); selector.register(stream, selectors.EVENT_READ)
    def kill():
        try: os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError: pass
    try:
        with (output/'process.log').open('wb') as log:
            while selector.get_map():
                elapsed = time.monotonic()-started
                if elapsed >= limits['seconds'] or cancel():
                    status, reason = ('cancelled','cancelled') if cancel() else ('timed_out','deadline')
                    kill(); break
                total = physical_bytes(limits['quota_root'])
                if total > limits['scene_limit']:
                    status, reason = 'execution_failed', 'scene_quota_exceeded'; kill(); break
                for item, _ in selector.select(min(.02, max(0, limits['seconds']-elapsed))):
                    data = os.read(item.fileobj.fileno(), 65536)
                    if not data: selector.unregister(item.fileobj); continue
                    observed += len(data)
                    chunk = data[:max(0, limits['text_limit']-kept)]
                    log.write(chunk); log.flush(); kept += len(chunk)
                    truncated |= len(chunk) != len(data)
            kill()  # also remove children that close pipes before their parent exits
        proc.wait(timeout=2)
    finally:
        kill(); proc.wait(timeout=2); selector.close()
        proc.stdout.close(); proc.stderr.close()
    if status=='observed':
        total=physical_bytes(limits['quota_root'])
        if total>limits['scene_limit']:status,reason='execution_failed','scene_quota_exceeded'
        elif proc.returncode:status,reason='execution_failed','process_exit_nonzero'
    return dict(status=status, reason=reason, reproduction_status='unknown', exit_code=proc.returncode,
                actual_argv=argv, truncated=truncated, observed_bytes=observed, retained_bytes=kept,
                elapsed_seconds=time.monotonic()-started)
