"""Candidate quality -> final source export -> frozen-source build -> identity receipt."""
import json
import pathlib

from .environment_alignment import file_identity,write_once
from .locked_builder import build_source,runtime_code_identity,verify_materials
from .quality import review_candidate
from .source import export_worktree,sha
from .validator import candidate_digest


class DeliveryBuilder:
    def __init__(self,workspace,contract,run,*,execution_template,allowed_case_ids):
        self.workspace=pathlib.Path(workspace);self.contract=contract;self.run=pathlib.Path(run)
        self.execution_template=execution_template;self.attempt=0
        if contract['case_id'] not in allowed_case_ids:raise ValueError('environment_not_released:'+contract['case_id'])
        # Check availability before a caller can spend model budget on this Case.
        verify_materials(contract,execution_template.get('materials',{}))
        self.runtime=[file_identity(pathlib.Path(__file__)),file_identity(pathlib.Path(__file__).with_name('quality.py'))]

    def __call__(self,candidate):
        self.attempt+=1;out=self.workspace/'output'/('delivery-%03d'%self.attempt);out.mkdir()
        if candidate_digest(self.workspace/'work/repo')!=candidate:raise ValueError('delivery_candidate_changed')
        if self.runtime!=[file_identity(pathlib.Path(__file__)),file_identity(pathlib.Path(__file__).with_name('quality.py'))]:raise ValueError('delivery_runtime_changed')
        quality=review_candidate(self.workspace/'original-source',self.workspace/'work/repo')
        feedback={'candidate_hash':candidate,'environment_hash':self.contract.get('contract_sha256'),
                  'validator':'final_source_locked_local','source_origin':'candidate','quality':quality,
                  'valid_repair':False,'status':'unverified','runtime_code':self.runtime}
        write_once(out/'quality.json',quality)
        if quality['status']=='rejected':
            feedback.update(status='review_rejected',failure_stage='candidate_review',log_path=str(out/'quality.json'))
        else:
            try:
                exported=export_worktree(self.workspace,out/'export')
            except (ValueError,OSError) as exc:
                reason=str(exc);logs=[p for p in (out/'export').glob('*.log') if p.is_file()]
                feedback.update(status='source_export_failed',failure_stage='source_export',reason=reason,
                                log_path=str(logs[-1]) if logs else str(out/'quality.json'))
            else:
                if candidate_digest(self.workspace/'work/repo')!=candidate:raise ValueError('delivery_candidate_changed_during_export')
                execution={**self.execution_template,'source_sha256':exported['dsc_sha256'],'runtime_code':runtime_code_identity()}
                receipt=build_source(pathlib.Path(exported['dsc']),self.contract,out/'build',source_origin='candidate',execution=execution)
                status={'succeeded':'success','build_failed':'build_failed','timeout':'timeout','invalid_artifacts':'invalid_artifacts'}.get(receipt['build_status'],'environment_error')
                feedback.update(status=status,source_export=exported,build_receipt=str(out/'build/receipt.json'),
                                log_path=str(out/'build/build.log'),artifacts=receipt.get('artifacts',[]),
                                failure_stage=receipt['build_status'],validation_level=receipt['validation_level'],
                                dependency_status=receipt['dependency_status'],execution_consistency=receipt['execution_consistency'],
                                environment_differences=receipt['differences'],environment_unknowns=receipt['unknowns'],
                                submitted_dsc_sha256=exported['dsc_sha256'],submitted_tree_sha256=receipt.get('source_identity',{}).get('tree',{}).get('sha256'))
                if status=='success' and quality['status']=='review_required':feedback['status']='review_required'
                feedback['valid_repair']=status=='success' and quality['status']=='clean' and quality['net_modified']
        write_once(out/'feedback.json',feedback)
        return feedback


def from_run(workspace,case,run,config):
    """Explicit opt-in for new runs; historical exploratory runner stays explicit."""
    from .environment_contract import load_catalog,make_contract
    path=pathlib.Path(config['environment_handoff']);handoff=json.loads(path.read_text())
    if config.get('environment_handoff_sha256')!=sha(path):raise ValueError('environment_handoff_changed')
    if not handoff['measurement_gate']['status'].startswith('passed'):raise ValueError('measurement_gate_not_passed')
    catalog_path=pathlib.Path(config['environment_catalog'])
    if sha(catalog_path)!=config.get('environment_catalog_sha256'):raise ValueError('environment_catalog_changed')
    contract=make_contract(load_catalog(catalog_path),case['case_id'])
    profile=config['execution_templates'][case['case_id']]
    return DeliveryBuilder(workspace,contract,run,execution_template=profile,
                           allowed_case_ids=handoff['next_agent_work_allowed']['case_runs_allowed'])
