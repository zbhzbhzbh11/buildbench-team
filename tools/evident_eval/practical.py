"""Explicit v29 execution overlay; official expectations and strict gate stay intact."""
import copy
import json
import pathlib
import shutil

from .delivery import DeliveryBuilder
from .environment_alignment import file_identity,write_once
from .environment_contract import digest
from .locked_builder import build_source,verify_materials
from .source import sha


def verified_json(identity):
    path=pathlib.Path(identity['path'])
    if path.is_symlink() or not path.is_file() or sha(path)!=identity['sha256']:
        raise ValueError('practical_identity_changed:'+path.name)
    return json.loads(path.read_text())


def execution_contract(official,profile):
    result=copy.deepcopy(official)
    if official['case_id']!=profile['case_id']:raise ValueError('practical_case_mismatch')
    for kind in ('manifest','buildconfig','dependency_lock'):
        result['checksums'][kind]=profile[kind]['sha256']
    result['practical_overlay']={'official_contract_sha256':official['contract_sha256'],
                                 'profile_sha256':digest(profile),'official_equivalence':False}
    result.pop('contract_sha256',None);result['contract_sha256']=digest(result)
    return result


class PracticalBuilder(DeliveryBuilder):
    # Keep package acceptance and extra quality independent, never accept bypasses as repairs.
    build_rejected_candidates=True

    def runtime_identity(self):
        return super().runtime_identity()+[file_identity(pathlib.Path(__file__))]

    def __init__(self,workspace,case,run,profile):
        self.profile=copy.deepcopy(profile)
        self.official=verified_json(profile['official_contract'])
        manifest=verified_json(profile['manifest'])
        if manifest['case_id']!=case['case_id']:raise ValueError('practical_case_mismatch')
        for kind in ('buildconfig','dependency_lock'):
            p=pathlib.Path(profile[kind]['path'])
            if p.is_symlink() or sha(p)!=profile[kind]['sha256']:raise ValueError('practical_identity_changed:'+kind)
        contract=execution_contract(self.official,profile)
        if sha(profile['wrapper'])!=contract['verification']['wrapper_sha256']:raise ValueError('wrapper_checksum_mismatch')
        execution={'backend':'deb-obs-build','image_id':profile['image_id'],'wrapper':profile['wrapper'],
                   'case_template':str(pathlib.Path(profile['manifest']['path']).parent),
                   'cpus':2,'memory':'8g','pids':2048,'practical_wall_guard_seconds':3600,
                   'materials':profile['materials']}
        self.verification={'validation_level':'practical-v29','official_equivalence':False,
                           'profile_sha256':digest(profile),'limits':profile['limits']}
        super().__init__(workspace,contract,run,execution_template=execution,allowed_case_ids=[case['case_id']])

    def build(self,dsc,output,execution):
        output.mkdir()
        raw=build_source(dsc,self.contract,output/'engine',source_origin='candidate',execution=execution)
        verify_materials(self.contract,execution['materials'])
        receipt=copy.deepcopy(raw)
        receipt.update(validation_level='practical-v29',expected=self.official,
                       execution_contract=self.contract,practical_profile=self.profile,official_equivalence=False,
                       raw_receipt=file_identity(output/'engine/receipt.json'))
        receipt['differences']+=self.profile['differences']
        receipt['unknowns']+=self.profile['limits']
        if raw.get('practical_diagnostic_guard_reached'):
            receipt['build_status']='inconclusive_diagnostic_guard'
        result=output/'engine/obs-results'
        if result.exists():(output/'obs-results').symlink_to(result.resolve(),target_is_directory=True)
        log=result/'build.log' if (result/'build.log').is_file() else output/'engine/build.log'
        if log.exists():shutil.copy2(log,output/'build.log')
        for name in ('source-changes-verification.json',):
            p=output/'engine'/name
            if p.exists():shutil.copy2(p,output/name)
        write_once(output/'receipt.json',receipt)
        return receipt


def from_run(workspace,case,run,config):
    catalog=verified_json({'path':config['practical_catalog'],'sha256':config['practical_catalog_sha256']})
    if catalog['schema']!='evident.practical-v29.v1':raise ValueError('practical_catalog_schema')
    profile=catalog['cases'][case['case_id']]
    return PracticalBuilder(workspace,case,run,profile)
