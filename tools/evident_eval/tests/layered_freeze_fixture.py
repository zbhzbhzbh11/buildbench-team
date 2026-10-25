"""Fresh finite AMD64 link/crash proof inside the fixed official ARM runtime."""
import hashlib
import json
from pathlib import Path
import sys
import time
from tools.evident_eval.scene_freeze import Material,RootMapping,WorkspaceView,SceneBudget,freeze_failure_scene,replay_permitted
from tools.evident_eval.version_proof import VersionGuard,load_trusted_contracts,run_guarded_direct
from tools.evident_eval.trace_strategy import capture_policy


def main():
    mode=sys.argv[1]
    pinpath=Path('/code/tools/evident_eval/tests/fixtures/scene_version_pins.json')
    digest=hashlib.sha256(pinpath.read_bytes()).hexdigest()
    contract=load_trusted_contracts(pinpath,digest).select(mode)
    materials=tuple(Material(path,item['role']) for path,item in contract.required.items())
    roots=(RootMapping('/input','/input'),)
    if mode=='link-rsp':roots+=(RootMapping('/compiler','/compiler'),)
    deadline=time.monotonic()+90;budget=SceneBudget(limit=2*1024**3)
    with VersionGuard(materials,roots,command_ref='command-'+mode,deadline=deadline,quota=2*1024**3,
                      cancel=lambda:False,response_relations=contract.response_relations) as guard:
        launch=run_guarded_direct(contract,guard,failure_ref='failure-'+mode,deadline=deadline,cancel=lambda:False)
        assert launch.returncode==(-11 if mode=='static-crash' else 1),launch.as_record()
        failure=dict(failure_id='failure-'+mode,context_id=launch.context_id,command_ref='command-'+mode,
                     phase='test' if mode=='static-crash' else 'link',role='test' if mode=='static-crash' else 'linker',
                     signal=11 if mode=='static-crash' else None)
        receipt=freeze_failure_scene(dict(build_request_id='synthetic-'+mode,candidate_hash='fixed-policy-'+digest,environment_id='I04-finite-native',capture_policy=capture_policy()),
            failure,WorkspaceView(roots,materials,'/retained',guard=guard,launch=launch,budget=budget),
            deadline=deadline,quota=2*1024**3,cancel=lambda:False)
        receipt['failure']=failure
        assert receipt['snapshot_complete'] and receipt['replay_context_complete'] and replay_permitted(receipt,contract=contract),receipt
        assert all(x['input_version_status']=='confirmed' for x in receipt['materials']),receipt
        Path('/retained/receipt.json').write_text(json.dumps(receipt,indent=2))
        Path('/retained/launch.json').write_text(json.dumps(launch.as_record(),indent=2))


if __name__=='__main__':main()
