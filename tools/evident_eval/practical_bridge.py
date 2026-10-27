"""Reuse frozen v29 environment code on the exact post-Agent source package.

The legacy controller/runner/Agent is never imported. Package acceptance and
additional quality review remain separate. This adapter cannot build in Agent.
"""
import copy
import hashlib
import importlib
import json
import pathlib
import sys
import time
import types

from .source import save, sha, source_filename
from .validator import candidate_digest

SUPPORT_FILES = frozenset(('practical.py','delivery.py','locked_builder.py',
    'environment_alignment.py','environment_contract.py','quality.py','source.py','validator.py'))


def _support(config):
    identity = config['practical_validator']
    root = pathlib.Path(identity['root'])
    files = identity['files']
    if set(files) != SUPPORT_FILES:
        raise ValueError('bridge_frozen_validator_file_set_changed')
    for name, expected in files.items():
        p = root/name
        if p.is_symlink() or not p.is_file() or sha(p) != expected:
            raise ValueError('bridge_frozen_validator_changed:'+name)
    name = '_evident_v29_'+hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()[:16]
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(root)]
        package.__package__ = name
        sys.modules[name] = package
    module = importlib.import_module(name+'.practical')
    if any(name+'.'+suffix in sys.modules for suffix in ('runner','timed','timed_agent')):
        raise ValueError('bridge_forbidden_legacy_execution_module')
    if pathlib.Path(module.__file__).resolve() != (root/'practical.py').resolve():
        raise ValueError('bridge_legacy_module_path_changed')
    return module


def _catalog(config, case_id):
    p = pathlib.Path(config['practical_catalog'])
    if p.is_symlink() or sha(p) != config['practical_catalog_sha256']:
        raise ValueError('bridge_practical_catalog_changed')
    value = json.loads(p.read_text())
    if value.get('schema') != 'evident.practical-v29.v1' or case_id not in value['cases']:
        raise ValueError('bridge_practical_case_missing')
    return value['cases'][case_id]


class PracticalFinalBridge:
    def __init__(self, workspace, case, run, config):
        self.workspace, self.case, self.run = pathlib.Path(workspace), case, pathlib.Path(run)
        self.config = config
        policy = config['controlled_runtime'].get('delivery_policy')
        local_round = policy == 'after_delivery' and config.get('validation_source') == 'local_development'
        if config['mode'] != 'development' or not (policy == 'candidate_first' or local_round):
            raise ValueError('bridge_explicit_candidate_first_development_required')
        self.profile = _catalog(config, case['case_id'])

    def __call__(self, candidate):
        start = time.monotonic()
        final = self.workspace
        if final.name != 'independent-final-workspace':
            raise ValueError('bridge_independent_final_only')
        agent = final.parent
        if not (agent/'agent-process-receipt.json').is_file():
            raise ValueError('bridge_agent_exit_required')
        audit = json.loads((final/'input/delivered-source.json').read_text())
        if audit.get('status') != 'verified':
            raise ValueError('bridge_verified_source_required')
        dsc = pathlib.Path(audit['dsc'])
        if dsc.is_symlink() or not dsc.is_file() or sha(dsc) != audit['dsc_sha256']:
            raise ValueError('bridge_delivered_dsc_changed')
        for item in audit['source_files']:
            name = item['name']
            try:
                source_filename(name)
            except ValueError:
                raise ValueError('bridge_unsafe_attachment') from None
            p = dsc.parent/name
            if p.is_symlink() or not p.is_file() or p.stat().st_size != item['bytes'] or sha(p) != item['sha256']:
                raise ValueError('bridge_delivered_attachment_changed')
        roundtrip = candidate_digest(dsc.parent/'roundtrip')
        # The original post-Agent export schema has no roundtrip-hash field.
        # It still has verified DSC/attachments and an actual clean unpack tree.
        if 'roundtrip_inventory_sha256' not in audit and audit.get('source_origin') != 'post_Agent_salvage':
            raise ValueError('bridge_budget_delivery_roundtrip_missing')
        if candidate != candidate_digest(final/'work/repo') or candidate != roundtrip or roundtrip != audit.get('roundtrip_inventory_sha256',roundtrip):
            raise ValueError('bridge_roundtrip_changed')
        original_candidate = candidate_digest(agent/'work/repo')
        if original_candidate != audit['candidate_hash']:
            raise ValueError('bridge_agent_candidate_changed')
        # Deliberately keep the original Agent workspace for quality review.
        # Its original-source is the failed input, not the delivered roundtrip.
        module = _support(self.config)
        builder = module.from_run(agent, self.case, self.run, self.config)
        raw = builder(original_candidate, exported_source=audit)
        if candidate_digest(agent/'work/repo') != original_candidate:
            raise ValueError('bridge_candidate_changed_during_acceptance')
        feedback = copy.deepcopy(raw)
        feedback['acceptance_status'] = raw['status']
        package = raw.get('package_build_status')
        # Do not turn an ABI hold into a package failure, nor into quality approval.
        if package == 'succeeded' and raw.get('artifacts'):
            feedback['status'] = 'success'
        elif package in ('build_failed','timeout','invalid_artifacts'):
            feedback['status'] = 'timeout' if package == 'timeout' else 'build_failed'
        else:
            feedback['status'] = 'environment_error'
        feedback['valid_repair'] = bool(raw.get('valid_repair') and feedback['status'] == 'success')
        feedback.update(candidate_hash=candidate, agent_candidate_hash=original_candidate,
            source_export=audit, submitted_dsc_sha256=audit['dsc_sha256'],
            delivery_roundtrip_sha256=roundtrip, validator='practical-v29-final-source-bridge',
            image=self.profile['image_id'], elapsed_seconds=time.monotonic()-start,
            official_environment=False, independent_after_agent_exit=True,
            raw_feedback_path=str(agent/'output'/('delivery-%03d'%getattr(builder,'attempt',1))/'feedback.json'))
        save(final/'output/practical-bridge-feedback.json', feedback)
        return feedback


def from_run(workspace, case, run, config):
    return PracticalFinalBridge(workspace, case, run, config)
