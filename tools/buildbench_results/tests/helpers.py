"""Synthetic evidence only. No imports from Agent or Runner."""
import copy
import hashlib
import json
import pathlib
import tempfile


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def write(root, name, value):
    p = pathlib.Path(root) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    raw = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    p.write_bytes(raw)
    return {'path': str(p), 'sha256': hashlib.sha256(raw).hexdigest()}


class Fixture:
    def __init__(self):
        # TEMP/TMP are set to a D-drive task directory by the test command.
        self.temp = tempfile.TemporaryDirectory(prefix='bb-results-')
        self.root = pathlib.Path(self.temp.name)
        spec = write(self.root, 'agent.md', b'frozen scoring spec')
        self.config = {
            'schema_version': 'buildbench.experiment.v1', 'experiment_id': 'synthetic-small',
            'simulation': True, 'statistics_cutoff': '2026-10-26T00:00:00Z',
            'cases': [{'case_id': 'case-a', 'source_sha256': '1'*64, 'original_tree_sha256': '2'*64, 'target_arch': 'aarch64'}],
            'identity': {'agent_git_sha': 'a'*40, 'agent_zip_sha256': 'b'*64,
                         'model': {'provider': 'synthetic', 'model': 'offline'},
                         'runner_version': 'c'*40, 'environment': {'version': 'synthetic-v1'},
                         'round_limit': 3, 'selection_rule': 'first_pass_else_last_legal_v1',
                         'scoring': {**spec, 'commit': 'd'*40}},
            'inputs': []}
        self.config['case_set_sha256'] = digest(self.config['cases'])
        self.proof = write(self.root, 'proof.json', {'synthetic': True, 'checks': 'explicit test fixture'})

    def close(self):
        self.temp.cleanup()

    def base(self, kind='round', cid='case-a'):
        # identity_digest excludes source paths, cutoff and inputs, but includes the complete contract.
        from tools.buildbench_results.identity import identity_digest
        c = next(x for x in self.config['cases'] if x['case_id'] == cid)
        return {'schema_version': 'buildbench.result-event.v1', 'kind': kind,
                'experiment_id': self.config['experiment_id'], 'identity_sha256': identity_digest(self.config),
                'case_id': cid, 'source_sha256': c['source_sha256'],
                'observed_at': '2026-10-25T12:00:00Z', 'evidence': [self.proof]}

    def round(self, number=1, status='passed', cid='case-a', **overrides):
        c = next(x for x in self.config['cases'] if x['case_id'] == cid)
        checks = {k: {'status': 'passed', 'evidence': [self.proof]} for k in
                  ['allowed_change', 'delivery', 'clean_replay', 'clean_build', 'recipe', 'artifacts', 'required_checks', 'policy']}
        e = {**self.base(cid=cid), 'round': number, 'raw_status': status,
             'original_tree_sha256': c['original_tree_sha256'],
             'candidate': {'tree_sha256': str(number+2)*64, 'dsc_sha256': str(number+3)*64,
                           'origin': 'current_agent', 'net_modified': True, 'legal_delivery': True},
             'build_candidate_sha256': str(number+2)*64, 'checks': checks,
             'failure': None, 'extra_checks': {'historical_abi': 'unknown'}}
        if status == 'failed':
            e['checks']['clean_build']['status'] = 'failed'
            e['failure'] = {'category': 'source_build', 'reason': 'compiler_error', 'evidence': [self.proof]}
        e.update(overrides)
        return e

    def official(self, raw='succeeded', rid='r1', candidate=None, **overrides):
        e = {**self.base('official'), 'receipt_id': rid, 'task_id': 'DV-test', 'revision': 1,
             'supersedes': None, 'raw_status': raw,
             'candidate_sha256': candidate or '3'*64, 'dsc_sha256': '4'*64,
             'source_url': 'https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-test'}
        e.update(overrides)
        return e

    def ended(self, cid='case-a'):
        return {**self.base('case', cid), 'lifecycle': 'ended', 'reason': 'explicit_stop'}

    def configure_cases(self, count):
        self.config['cases'] = [{**self.config['cases'][0], 'case_id': f'case-{i:03}'} for i in range(count)]
        self.config['case_set_sha256'] = digest(self.config['cases'])

    def clone(self, value):
        return copy.deepcopy(value)
