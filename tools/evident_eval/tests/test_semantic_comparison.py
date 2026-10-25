"""I12 adversarial comparator inputs; no post-run allowance changes."""
import copy
import importlib.util
import json
from pathlib import Path
import unittest


class SemanticComparison(unittest.TestCase):
    def comparator(self):
        name='tools.evident_eval.tests.layered_semantic_compare'
        self.assertIsNotNone(importlib.util.find_spec(name),'delivered I09 comparator missing')
        return __import__(name,fromlist=['compare'])

    def record(self):
        decision=json.loads((Path(__file__).parent/'fixtures/layered_acceptance/I09-execution-decision-v4.json').read_bytes())
        return dict(**decision['semantic_fields'],architecture='amd64',artifacts={'probe.o':'1'*64,'probe':'2'*64},
            elf={'probe.o':{'machine':62,'type':1},'probe':{'machine':62,'type':3}},
            phases={'compile':{'exit':0,'signal':None},'link':{'exit':0,'signal':None},
                    'program':{'exit':7,'signal':None},'crash':{'exit':None,'signal':11}},
            functional_output='stable-data',enosys=[],unexpected_crashes=[],
            directory=[{'relative_path':'data','type':'directory','mode':493,'link_target':None}],
            tar=[{'name':'data','type':'5','mode':493,'uid':0,'gid':0,'uname':'root','gname':'root',
                  'linkname':'','file_payload_sha256':None,'mtime':100}],
            resource_report={'wall_seconds':1.0,'cpu_seconds':.5,'peak_rss':4096})

    def test_I12_preallowed_time_fields_only(self):
        api=self.comparator();base=self.record();changed=copy.deepcopy(base)
        changed['tar'][0]['mtime']=200;changed['resource_report']={'wall_seconds':2.,'cpu_seconds':1.,'peak_rss':8192}
        result=api.compare(base,changed)
        self.assertTrue(result['equal'],result)
        self.assertEqual(set(result['allowed_differences']),{'tar.0.mtime','resource_report.wall_seconds','resource_report.cpu_seconds','resource_report.peak_rss'})
        self.assertEqual(base['tar'][0]['mtime'],100,'comparison must not rewrite raw evidence')

    def test_I12_content_architecture_exit_signal_enosys_and_unknown_rejected(self):
        api=self.comparator();base=self.record()
        mutations=(('file',lambda r:r['artifacts'].__setitem__('probe','3'*64)),
            ('symbol_or_code',lambda r:r['artifacts'].__setitem__('probe.o','4'*64)),
            ('architecture',lambda r:r['elf']['probe'].__setitem__('machine',183)),
            ('exit',lambda r:r['phases']['program'].__setitem__('exit',0)),
            ('signal',lambda r:r['phases']['crash'].__setitem__('signal',6)),
            ('enosys',lambda r:r['enosys'].append('new syscall ENOSYS')),
            ('compiler_crash',lambda r:r['unexpected_crashes'].append('cc1 SIGSEGV')),
            ('unknown',lambda r:r.__setitem__('unlisted','changed')),
            ('unknown_tar',lambda r:r['tar'][0].__setitem__('unexpected',1)),
            ('temp_path',lambda r:r.__setitem__('functional_output','/tmp/unlisted-change')),
            ('missing',lambda r:r['artifacts'].pop('probe')),
            ('mode',lambda r:r['directory'][0].__setitem__('mode',511)))
        for name,mutate in mutations:
            with self.subTest(name=name):
                changed=copy.deepcopy(base);mutate(changed)
                self.assertFalse(api.compare(base,changed)['equal'],name)

    def test_policy_and_coverage_cannot_be_removed_or_upgraded(self):
        api=self.comparator()
        for mutate in (lambda r:r.__setitem__('capture_policy','layered-attach-v2-bounded-batch'),
                       lambda r:r['coverage'].__setitem__('unobserved_syscalls','complete'),
                       lambda r:r.pop('coverage')):
            record=self.record();mutate(record)
            self.assertFalse(api.compare(record,copy.deepcopy(record))['equal'])

    def test_I12_frozen_rule_hash_and_no_unlisted_fields(self):
        api=self.comparator();base=self.record();changed=copy.deepcopy(base)
        base['unlisted']=changed['unlisted']='same-but-unapproved'
        self.assertFalse(api.compare(base,changed)['equal'])
        rules=Path(__file__).parent/'fixtures/layered_acceptance/I09比较规则.json'
        self.assertEqual(api.RULE_SHA256,__import__('hashlib').sha256(rules.read_bytes()).hexdigest())

    def test_identical_invalid_semantics_and_non_numeric_allowances_are_rejected(self):
        api=self.comparator()
        mutations=(lambda r:r['resource_report'].__setitem__('wall_seconds','not-a-time'),
            lambda r:r['resource_report'].__setitem__('cpu_seconds',float('nan')),
            lambda r:r['tar'][0].__setitem__('mtime',True),
            lambda r:r['phases']['program'].__setitem__('exit',0),
            lambda r:r['enosys'].append('ENOSYS'),
            lambda r:r['unexpected_crashes'].append('compiler SIGSEGV'),
            lambda r:r['elf']['probe'].__setitem__('machine',183))
        for mutate in mutations:
            record=self.record();mutate(record)
            self.assertFalse(api.compare(record,copy.deepcopy(record))['equal'],record)


if __name__=='__main__':unittest.main()
