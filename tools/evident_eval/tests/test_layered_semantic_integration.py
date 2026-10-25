"""I09 actual ARM/AMD target triplets and I12 actual-artifact adversaries."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import uuid

from tools.evident_eval import official
from tools.evident_eval.child_environment import child_environment
from tools.evident_eval.tests.layered_semantic_compare import compare,RULES,RULE_SHA256


class FixedSemanticIntegration(unittest.TestCase):
    def test_I09_two_architectures_actual_triplets_and_I12_artifact_mutations(self):
        source=Path(__file__).resolve().parents[3]
        fixtures=Path(__file__).parent/'fixtures/layered_acceptance'
        pinfile=fixtures/'semantic_payload_pins.json'
        self.assertTrue(pinfile.is_file(),'prepared architecture-specific C/ELF pins required')
        pins=json.loads(pinfile.read_bytes())
        shared_tools=json.loads((fixtures/'semantic_shared_tools.json').read_bytes())
        self.assertEqual(shared_tools['image'],official.IMAGE)
        self.assertEqual(pins['rule_sha256'],RULE_SHA256)
        self.assertEqual(pins['decision_sha256'],hashlib.sha256((fixtures/'I09-execution-decision-v4.json').read_bytes()).hexdigest())
        native=Path('/opt/buildbench-official10/offline-checks/investigation2-20261023/native-tools-v2')
        tool_pins=json.loads((native/'pins.json').read_bytes())
        for name,digest in tool_pins.items():self.assertEqual(hashlib.sha256(Path(name).read_bytes()).hexdigest(),digest,name)
        inventories=json.loads((fixtures/'compiler-fixture-inputs.json').read_bytes())['architectures']
        evidence=Path(os.environ['EVIDENT_ACCEPTANCE_DIR'])/'I09'
        evidence.mkdir(parents=True,exist_ok=False)
        source_before={str(p.relative_to(source)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (source/'tools/evident_eval').rglob('*.py')}
        rows=[];records={};comparisons=[]
        with tempfile.TemporaryDirectory(prefix='evident-i09-') as tmp:
            base=Path(tmp)
            for architecture,profile in RULES['architectures'].items():
                compiler=Path(profile['compiler_root'])
                inventory=next(x for x in inventories if x['architecture']==architecture)
                self.assertEqual(pins['architectures'][architecture]['inventory_sha256'],inventory['inventory_sha256'])
                self.assertEqual(pins['architectures'][architecture]['input_sha256']['filesystem.c'],hashlib.sha256((fixtures/'filesystem.c').read_bytes()).hexdigest())
                expected={item['path'] for item in inventory['files']}
                actual={str(p.relative_to(compiler)) for p in compiler.rglob('*') if p.relative_to(compiler).parts[0] not in ('work','tmp')}
                self.assertEqual(actual,expected)
                for item in inventory['files']:
                    path=compiler/item['path']
                    if item['kind']=='file':self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),item['sha256'])
                    elif item['kind']=='symlink':self.assertEqual(os.readlink(path),item['target'])
                inputs=base/(architecture+'-input');inputs.mkdir()
                (inputs/'probe.c').write_text(RULES['fixtures']['compile-link-exit']['source'])
                for name,item in pins['architectures'][architecture]['artifacts'].items():
                    data=Path(item['path']).read_bytes();self.assertEqual(hashlib.sha256(data).hexdigest(),item['sha256'])
                    self.assertEqual(int.from_bytes(data[18:20],'little'),profile['elf_machine'])
                    (inputs/name).write_bytes(data);(inputs/name).chmod(0o755)
                input_pins={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs.iterdir()}
                (evidence/(architecture+'-inputs.json')).write_text(json.dumps(dict(files=input_pins,compiler_inventory=inventory['inventory_sha256'],
                    native_tools=tool_pins,shared_tools=shared_tools,payload_pins=pins['architectures'][architecture],rule_sha256=RULE_SHA256,
                    shared_driver_architecture='arm64',target_architecture=architecture),indent=2))
                for mode in ('off','basic','failure_detail'):
                    label=architecture+'-'+mode;out=base/label;out.mkdir();name='evident-i09-'+uuid.uuid4().hex
                    private_tmp=base/(label+'-tmp');private_tmp.mkdir();private_tmp.chmod(0o1777)
                    docker=['docker','--host',official.SOCKET]
                    command=[*docker,'run','--rm','--pull=never','--network=none','--privileged','--platform=linux/arm64','--name',name,
                        '--cpus=2','--cpuset-cpus=0,2','--memory=8g','--pids-limit=512','--env','TMPDIR=/work',
                        '-v',str(source)+':/code:ro','-v',str(native)+':/native:ro','-v',str(out)+':/work',
                        '-v',str(compiler)+':/fixture:ro','-v',str(inputs)+':/fixture/input:ro','-v',str(out)+':/fixture/work',
                        '-v',str(private_tmp)+':/fixture/tmp',
                        '--workdir','/code','--entrypoint','/usr/bin/python3',official.IMAGE,'-B','-m',
                        'tools.evident_eval.tests.layered_semantic_runtime',mode,architecture,official.IMAGE]
                    try:
                        try:result=subprocess.run(command,env=child_environment(),capture_output=True,text=True,timeout=120)
                        except subprocess.TimeoutExpired as error:result=subprocess.CompletedProcess(command,124,str(error.stdout),str(error.stderr))
                    finally:clean=subprocess.run([*docker,'rm','-f',name],env=child_environment(),capture_output=True,text=True,timeout=15)
                    shutil.copytree(out,evidence/label)
                    raw={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*') if p.is_file()}
                    row=dict(label=label,command=command,returncode=result.returncode,stdout=result.stdout,stderr=result.stderr,
                             cleanup_returncode=clean.returncode,raw_sha256=raw)
                    rows.append(row);(evidence/'runs.json').write_text(json.dumps(rows,indent=2))
                    if (out/'semantic.json').is_file():records[label]=json.loads((out/'semantic.json').read_bytes())
                    with self.subTest(label=label):
                        self.assertTrue(clean.returncode==0 or 'No such container' in clean.stderr,clean.stderr)
                        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                for mode in ('basic','failure_detail'):
                    baseline=records.get(architecture+'-off');observed=records.get(architecture+'-'+mode)
                    comparison=compare(baseline,observed);comparisons.append(dict(architecture=architecture,mode=mode,**comparison))
                    with self.subTest(architecture=architecture,comparison=mode):self.assertTrue(comparison['equal'],comparison)
            (evidence/'comparisons.json').write_text(json.dumps(comparisons,indent=2))
            # I12 uses a real retained ELF; mutate one byte and retain both files.
            original=evidence/'amd64-off/probe'
            self.assertTrue(original.is_file())
            changed=bytearray(original.read_bytes());changed[-1]^=1
            (evidence/'I12-mutated-probe').write_bytes(changed)
            baseline=records['amd64-off'];adversary=copy.deepcopy(baseline)
            adversary['artifacts']['probe']=hashlib.sha256(changed).hexdigest()
            outcome=compare(baseline,adversary)
            (evidence/'I12-actual-artifact.json').write_text(json.dumps(dict(comparison=outcome,
                original_sha256=hashlib.sha256(original.read_bytes()).hexdigest(),mutated_sha256=hashlib.sha256(changed).hexdigest()),indent=2))
            self.assertFalse(outcome['equal'])
            adversaries=[]
            allowed=copy.deepcopy(baseline);allowed['tar'][0]['mtime']+=1
            allowed['resource_report']['wall_seconds']+=1
            outcome=compare(baseline,allowed);self.assertTrue(outcome['equal'],outcome)
            adversaries.append(dict(kind='allowed_time',comparison=outcome,raw=allowed))
            mutations={
                'architecture':lambda r:r['elf']['probe'].__setitem__('machine',183),
                'exit':lambda r:r['phases']['program'].__setitem__('exit',0),
                'signal':lambda r:r['phases']['crash'].__setitem__('signal',6),
                'enosys':lambda r:r['enosys'].append('ENOSYS'),
                'compiler_crash':lambda r:r['unexpected_crashes'].append('compiler SIGSEGV'),
                'unlisted':lambda r:r.__setitem__('unlisted','not permitted'),
                'functional_output':lambda r:r.__setitem__('functional_output','changed')}
            for kind,mutate in mutations.items():
                adversary=copy.deepcopy(baseline);mutate(adversary);outcome=compare(baseline,adversary)
                adversaries.append(dict(kind=kind,comparison=outcome,raw=adversary))
                self.assertFalse(outcome['equal'],kind)
            # ELF64 section headers identify actual code and symbol-table bytes.
            data=original.read_bytes();offset=int.from_bytes(data[40:48],'little')
            size=int.from_bytes(data[58:60],'little');count=int.from_bytes(data[60:62],'little')
            sections=[data[offset+i*size:offset+(i+1)*size] for i in range(count)]
            names=sections[int.from_bytes(data[62:64],'little')]
            strings=data[int.from_bytes(names[24:32],'little'):][:int.from_bytes(names[32:40],'little')]
            section_names={strings[int.from_bytes(item[:4],'little'):].split(b'\0')[0].decode():item for item in sections}
            for name in ('.text','.symtab'):
                section=section_names[name];at=int.from_bytes(section[24:32],'little')
                self.assertGreater(int.from_bytes(section[32:40],'little'),0)
                changed=bytearray(data);changed[at]^=1
                path=evidence/('I12-mutated-'+name[1:]);path.write_bytes(changed)
                adversary=copy.deepcopy(baseline);adversary['artifacts']['probe']=hashlib.sha256(changed).hexdigest()
                outcome=compare(baseline,adversary);self.assertFalse(outcome['equal'])
                adversaries.append(dict(kind=name,comparison=outcome,raw_sha256=adversary['artifacts']['probe']))
            (evidence/'I12-adversaries.json').write_text(json.dumps(adversaries,indent=2))
        after={name:hashlib.sha256((source/name).read_bytes()).hexdigest() for name in source_before}
        (evidence/'source.json').write_text(json.dumps(dict(before=source_before,after=after),indent=2))
        self.assertEqual(source_before,after)
