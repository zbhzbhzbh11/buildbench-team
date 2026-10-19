"""Candidate quality -> final source export -> frozen-source build -> identity receipt."""
import copy
import json
import pathlib

from .environment_alignment import file_identity,write_once
from .environment_contract import digest
from .locked_builder import build_source,runtime_code_identity,verify_materials,verify_dsc
from .quality import review_candidate
from .source import export_worktree,sha
from .validator import candidate_digest


def verify_evidence_files(records):
    for record in records:
        path=pathlib.Path(record['path'])
        if path.is_symlink() or not path.is_file() or path.stat().st_size!=record['bytes'] or sha(path)!=record['sha256']:
            raise ValueError('cached_evidence_changed:'+path.name)


class BuildFeedback:
    """Explicit comparison adapter: package verdict and quality remain separate.

    The underlying final acceptance receipt is never rewritten. In particular,
    a package that builds with an ABI review hold is not an effective repair.
    """
    def __init__(self,builder):
        self.builder=builder;self.contract=builder.contract

    def __call__(self,candidate):
        feedback=copy.deepcopy(self.builder(candidate))
        feedback['acceptance_status']=feedback['status']
        if feedback['status']=='review_required' and feedback.get('package_build_status')=='succeeded' and feedback.get('artifacts'):
            feedback['status']='success'
        elif feedback['status'] in ('review_rejected','source_export_failed','invalid_artifacts'):
            feedback['status']='build_failed'
        return feedback


class DeliveryBuilder:
    build_rejected_candidates=False

    def runtime_identity(self):
        return [file_identity(pathlib.Path(__file__)),file_identity(pathlib.Path(__file__).with_name('quality.py'))]

    def build(self,dsc,output,execution):
        return build_source(dsc,self.contract,output,source_origin='candidate',execution=execution)

    def __init__(self,workspace,contract,run,*,execution_template,allowed_case_ids):
        self.workspace=pathlib.Path(workspace);self.contract=copy.deepcopy(contract);self.run=pathlib.Path(run)
        self.execution_template=copy.deepcopy(execution_template);self.attempt=0;self.results={}
        if contract['case_id'] not in allowed_case_ids:raise ValueError('environment_not_released:'+contract['case_id'])
        # Check availability before a caller can spend model budget on this Case.
        verify_materials(contract,execution_template.get('materials',{}))
        self.runtime=self.runtime_identity()

    def __call__(self,candidate,*,exported_source=None):
        self.attempt+=1;out=self.workspace/'output'/('delivery-%03d'%self.attempt);out.mkdir()
        if candidate_digest(self.workspace/'work/repo')!=candidate:raise ValueError('delivery_candidate_changed')
        if exported_source is not None:
            if exported_source.get('candidate_hash')!=candidate:raise ValueError('delivered_candidate_mismatch')
            actual=verify_dsc(exported_source['dsc'])
            if actual['dsc']['sha256']!=exported_source['dsc_sha256'] or actual['source_files']!=exported_source['source_files']:
                raise ValueError('delivered_source_changed')
        if self.runtime!=self.runtime_identity():raise ValueError('delivery_runtime_changed')
        key=digest({'candidate':candidate,'contract':self.contract,'execution':self.execution_template,'host':runtime_code_identity(),'delivery':self.runtime})
        if exported_source is not None:key=digest({'base':key,'delivered_dsc':exported_source['dsc_sha256']})
        if key in self.results:
            feedback=copy.deepcopy(self.results[key]);export=feedback.get('source_export')
            if export and verify_dsc(export['dsc'])['dsc']['sha256']!=export['dsc_sha256']:raise ValueError('cached_source_changed')
            verify_evidence_files(feedback.get('verified_evidence_files',[]))
            feedback.update(duplicate_validation=True,reuse_reason='same candidate/environment/source/runtime already validated; new experiment requires a new explicit run')
            write_once(out/'feedback.json',feedback);return feedback
        quality=review_candidate(self.workspace/'original-source',self.workspace/'work/repo')
        feedback={'candidate_hash':candidate,'environment_hash':self.contract.get('contract_sha256'),
                  'validator':'final_source_locked_local','source_origin':'candidate','quality':quality,
                  'valid_repair':False,'status':'unverified','runtime_code':self.runtime}
        write_once(out/'quality.json',quality)
        if quality['status']=='rejected' and not self.build_rejected_candidates:
            feedback.update(status='review_rejected',failure_stage='candidate_review',log_path=str(out/'quality.json'))
        else:
            try:
                exported=copy.deepcopy(exported_source) if exported_source is not None else export_worktree(self.workspace,out/'export')
            except (ValueError,OSError) as exc:
                reason=str(exc);logs=[p for p in (out/'export').glob('*.log') if p.is_file()]
                feedback.update(status='source_export_failed',failure_stage='source_export',reason=reason,
                                log_path=str(logs[-1]) if logs else str(out/'quality.json'))
            else:
                if candidate_digest(self.workspace/'work/repo')!=candidate:raise ValueError('delivery_candidate_changed_during_export')
                execution={**self.execution_template,'source_sha256':exported['dsc_sha256'],'runtime_code':runtime_code_identity()}
                receipt=self.build(pathlib.Path(exported['dsc']),out/'build',execution)
                status={'succeeded':'success','build_failed':'build_failed','timeout':'timeout','invalid_artifacts':'invalid_artifacts'}.get(receipt['build_status'],'environment_error')
                feedback.update(status=status,source_export=exported,build_receipt=str(out/'build/receipt.json'),
                                log_path=str(out/'build/build.log'),artifacts=receipt.get('artifacts',[]),
                                failure_stage=receipt['build_status'],validation_level=receipt['validation_level'],
                                dependency_status=receipt['dependency_status'],execution_consistency=receipt['execution_consistency'],
                                environment_differences=receipt['differences'],environment_unknowns=receipt['unknowns'],
                                expected_environment=receipt['expected'],observed_environment=receipt['observed'],
                                submitted_dsc_sha256=exported['dsc_sha256'],submitted_tree_sha256=receipt.get('source_identity',{}).get('tree',{}).get('sha256'))
                feedback['package_build_status']=receipt['build_status']
                if quality['status']=='rejected':feedback['status']='review_rejected'
                elif status=='success' and quality['status']=='review_required':feedback['status']='review_required'
                feedback['valid_repair']=status=='success' and quality['status']=='clean' and quality['net_modified']
                paths=[out/'build/receipt.json']
                if (out/'build/source-changes-verification.json').is_file():paths.append(out/'build/source-changes-verification.json')
                artifact_root=out/'build/obs-results/artifacts'
                if artifact_root.is_dir():paths.extend(p for p in artifact_root.iterdir() if p.is_file())
                else:
                    paths.extend(out/'build'/artifact['name'] for artifact in receipt.get('artifacts',[]))
                    paths.extend((out/'build').glob('*.changes'))
                feedback['verified_evidence_files']=[file_identity(path) for path in paths]
        write_once(out/'feedback.json',feedback)
        self.results[key]=copy.deepcopy(feedback)
        return feedback


def from_run(workspace,case,run,config):
    """Explicit opt-in for new runs; historical exploratory runner stays explicit."""
    from .environment_contract import load_catalog,make_contract
    path=pathlib.Path(config['environment_handoff']);handoff=json.loads(path.read_text())
    if config.get('environment_handoff_sha256')!=sha(path):raise ValueError('environment_handoff_changed')
    if not handoff['measurement_gate']['status'].startswith('passed'):raise ValueError('measurement_gate_not_passed')
    catalog_path=pathlib.Path(config['environment_catalog'])
    if sha(catalog_path)!=config.get('environment_catalog_sha256'):raise ValueError('environment_catalog_changed')
    catalog=load_catalog(catalog_path)
    if case['case_id'] in config.get('local_profiles',{}):
        if case['platform']['target_arch']!='riscv64' or any(entry['case_id']==case['case_id'] for entry in catalog['cases']):
            raise ValueError('official_case_cannot_use_local_materialization_fallback')
        from .local_profile import LocalDeliveryBuilder
        profile=config['local_profiles'][case['case_id']]
        return LocalDeliveryBuilder(workspace,case,run,profile_path=profile['path'],profile_sha256=profile['sha256'],
                                    allowed_case_ids=handoff['next_agent_work_allowed']['case_runs_allowed'])
    contract=make_contract(catalog,case['case_id'])
    profile=config['execution_templates'][case['case_id']]
    return DeliveryBuilder(workspace,contract,run,execution_template=profile,
                           allowed_case_ids=handoff['next_agent_work_allowed']['case_runs_allowed'])
