"""Mandatory final-source joint runs. No unavailable or skipped substitutes."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import unittest
import uuid
from tools.evident_eval import official
from tools.evident_eval.child_environment import child_environment


class FixedRuntimeIntegration(unittest.TestCase):
    def test_I07_actual_attach_performance_five_repeats(self):
        source=Path(__file__).resolve().parents[3]
        native=Path('/opt/buildbench-official10/offline-checks/investigation2-20261023/native-tools-v2')
        pins=json.loads((native/'pins.json').read_text())
        for path,digest in pins.items():self.assertEqual(hashlib.sha256(Path(path).read_bytes()).hexdigest(),digest,path)
        code_before={str(p.relative_to(source)):hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in (source/'tools/evident_eval').rglob('*.py')}
        rows=[]
        evidence=Path(os.environ['EVIDENT_ACCEPTANCE_DIR'])/'I07' if os.environ.get('EVIDENT_ACCEPTANCE_DIR') else None
        if evidence:evidence.mkdir(parents=True,exist_ok=False)
        with tempfile.TemporaryDirectory(prefix='evident-i07-') as tmp:
            root=Path(tmp)
            for workload in ('files','process_tree'):
                for repeat in range(5):
                    for mode in ('off','basic','failure_detail'):
                        label=f'{workload}-{repeat}-{mode}';out=root/label;out.mkdir()
                        name='evident-i07-'+uuid.uuid4().hex
                        docker=['docker','--host',official.SOCKET]
                        command=[*docker,'run','--rm','--pull=never','--network=none','--privileged','--platform=linux/arm64',
                            '--name',name,'--cpus=2','--cpuset-cpus=0,2','--memory=8g','--pids-limit=512',
                            '-v',str(source)+':/code:ro','-v',str(native)+':/native:ro','-v',str(out)+':/work',
                            '--workdir','/code','--entrypoint','/usr/bin/python3',official.IMAGE,'-B','-m',
                            'tools.evident_eval.tests.layered_runtime_measure',mode,workload,official.IMAGE]
                        try:
                            try:result=subprocess.run(command,env=child_environment(),capture_output=True,text=True,timeout=120)
                            except subprocess.TimeoutExpired as error:
                                result=subprocess.CompletedProcess(command,124,str(error.stdout),str(error.stderr))
                        finally:
                            clean=subprocess.run([*docker,'rm','-f',name],env=child_environment(),capture_output=True,text=True,timeout=10)
                        record=dict(label=label,command=command,returncode=result.returncode,stdout=result.stdout,stderr=result.stderr,
                                    cleanup_returncode=clean.returncode,cleanup_stderr=clean.stderr)
                        if (out/'measurement.json').exists():record['measurement']=json.loads((out/'measurement.json').read_text())
                        rows.append(record)
                        if evidence:
                            # Measurement has ended. Keep all evidence, not the
                            # 2000 synthetic workload files used during the run.
                            shutil.copytree(out,evidence/label,ignore=lambda path,names: {'data'} if Path(path)==out else set())
                            (evidence/'runs.json').write_text(json.dumps(rows,indent=2))
                        with self.subTest(label=label):
                            self.assertTrue(clean.returncode==0 or 'No such container' in clean.stderr,clean.stderr)
                            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            comparisons=[]
            for workload in ('files','process_tree'):
                grouped={mode:[r['measurement']['wall_seconds'] for r in rows if r.get('measurement',{}).get('workload')==workload and r['measurement']['mode']==mode]
                         for mode in ('off','basic','failure_detail')}
                medians={k:statistics.median(v) if v else None for k,v in grouped.items()}
                complete=all(len(values)==5 for values in grouped.values())
                comparisons.append(dict(workload=workload,medians=medians,counts={k:len(v) for k,v in grouped.items()},
                    passed=complete and (medians['basic']<=medians['off']*1.30 or medians['basic']-medians['off']<=1.0)))
            after={name:hashlib.sha256((source/name).read_bytes()).hexdigest() for name in code_before}
            original_threshold_passed=all(x['passed'] for x in comparisons)
            authorization=Path(__file__).parent/'fixtures/I07-performance-authorization-20261025.md'
            authorization_sha256=hashlib.sha256(authorization.read_bytes()).hexdigest()
            self.assertEqual(authorization_sha256,'4a4ff751a92f15ff320e58ea4021fecce79461377a433e4e88d6b958844e8108')
            # The user accepted slight I07 overhead, not missing/failed samples.
            # D binding separately requires an assessment of these exact runs.
            complete=all(x['counts']==dict(off=5,basic=5,failure_detail=5) for x in comparisons)
            nonperformance_passed=(complete and code_before==after and all(
                r['returncode']==0 and (r['cleanup_returncode']==0 or 'No such container' in r['cleanup_stderr']) for r in rows))
            acceptance=dict(status=('passed' if original_threshold_passed else 'accepted_exception') if nonperformance_passed else 'failed',
                original_threshold_passed=original_threshold_passed,exception_applied=not original_threshold_passed and nonperformance_passed,
                authorization_sha256=authorization_sha256,
                reason='User: 超了一点点无所谓; actual-run controller assessment required before binding' if not original_threshold_passed else 'original threshold met')
            if evidence:
                shutil.copyfile(authorization,evidence/'authorization.md')
                (evidence/'summary.json').write_text(json.dumps(dict(comparisons=comparisons,source_before=code_before,source_after=after,acceptance=acceptance),indent=2))
            self.assertEqual(code_before,after)
            self.assertTrue(nonperformance_passed,rows)
            self.assertTrue(original_threshold_passed or acceptance['status']=='accepted_exception',comparisons)


if __name__=='__main__':unittest.main()
