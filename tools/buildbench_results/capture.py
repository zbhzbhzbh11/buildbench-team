"""Build a reporting configuration from explicitly named archived Runner files."""
import hashlib
import pathlib

from .identity import digest, validate_config
from .snapshot import strict_json


def ref(path):
    path=pathlib.Path(path).resolve()
    return {'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}


def capture_runner(run, scoring, catalog, cutoff, *, experiment_id=None):
    run=pathlib.Path(run).resolve()
    freeze_ref=ref(run/'freeze.json')
    freeze=strict_json((run/'freeze.json').read_bytes())
    if freeze.get('frozen') is not True:
        raise ValueError('runner_not_frozen')
    catalog_path=pathlib.Path(catalog['path'])
    catalog_bytes=catalog_path.read_bytes()
    if hashlib.sha256(catalog_bytes).hexdigest()!=catalog['sha256']:
        raise ValueError('catalog_changed_during_capture')
    known={c['case_id']:c for c in strict_json(catalog_bytes)['cases']}
    cases=[]
    for cid in freeze['case_ids']:
        c=known[cid]
        cases.append({'case_id':cid,'source_sha256':c['integrity']['source_input_aggregate_sha256'],
                      'original_tree_sha256':freeze.get('vm_original_trees',{}).get(cid),
                      'target_arch':c['platform']['target_arch']})
    inputs=[{**ref(run/'local-rounds.json'),'format':'evident-local-rounds-v1','freeze':freeze_ref,'observed_at':cutoff}]
    official=run/'final-upload-reconciliation.json'
    if official.exists():
        inputs.append({**ref(official),'format':'evident-final-official-reconciliation-observation-v1',
                       'freeze':freeze_ref,'selection':ref(run/'final-selection.json'),
                       'upload_intent':ref(run/'final-upload-intent.json'),'local_rounds':ref(run/'local-rounds.json')})
    config={'schema_version':'buildbench.experiment.v1',
            'experiment_id':experiment_id or run.name,'simulation':False,'statistics_cutoff':cutoff,
            'cases':cases,'case_set_sha256':digest(cases),
            'identity':{'agent_git_sha':freeze.get('agent_source_commit'),'agent_zip_sha256':freeze.get('package_sha256'),
                        'model':freeze.get('provider'),'runner_version':freeze.get('code_commit'),
                        'environment':{'version':'archived-runner-environment-contract-v1',
                                       'contract_sha256':digest(freeze.get('vm_runner') or freeze.get('build_profiles') or {}),
                                       'classification':'local_substitute_not_official_equivalent'},
                        'round_limit':freeze.get('external_max_rounds'),
                        'selection_rule':'first_pass_else_last_legal_v1','scoring':scoring},
            'inputs':inputs,
            'identity_evidence':[freeze_ref,catalog],
            'provenance':{'assessment_kind':'retrospective_readonly_rescore',
                          'original_run':str(run),'original_freeze':freeze_ref,
                          'original_scoring_version':'not_recorded_in_legacy_freeze',
                          'selection_rule_basis':'agent.md 7.5; reporting recompute only; archived actual selection retained separately',
                          'evidence':[catalog,freeze_ref],
                          'limitations':['旧协议未记录新计分规范版本；本配置只冻结本次只读重算，不改原实验。',
                                         '旧版receipt若没有完整必需检查断言，按待定列出缺证。']}}
    validate_config(config)
    if freeze.get('agent_package'):
        package=pathlib.Path(freeze['agent_package'])
        if not package.is_absolute():
            package=run/package
        config['identity_evidence'].append({'path':str(package),'sha256':freeze['package_sha256']})
    return config
