import hashlib
import json
import pathlib
import tempfile
import unittest
import zipfile
from tools.evident_eval import selection


class Selection(unittest.TestCase):
    def fixture(self,root):
        datasets=['buildbench-development-cases-v0.1','buildbench-local-failures-v0.1']
        archives=[root/(d+'.zip') for d in datasets];cases=[]
        with zipfile.ZipFile(archives[0],'w') as official,zipfile.ZipFile(archives[1],'w') as local:
            for i in range(30):
                source,target=('aarch64','x86_64') if i<12 else ('x86_64','aarch64') if i<24 else ('x86_64','riscv64')
                group='official_fixed24' if i<24 else 'local_riscv6';dataset=datasets[0 if i<24 else 1]
                entry={'case_id':('test-case-%02d' if i<24 else 'local-x86_64-riscv64-%02d')%i,'group':group,'dataset':dataset,'platform':{'source_arch':source,'target_arch':target,'direction':source+'-to-'+target},'package':{'name':'toy','version':'1'},'source_input_aggregate_sha256':'a'*64,'target_failure_log_sha256':hashlib.sha256(b'error\n').hexdigest()}
                case={k:entry[k] for k in ['case_id','platform','package']};case.update(release={'dataset':dataset},integrity={'source_input_aggregate_sha256':'a'*64},paths={'target_failure_log':'logs/target-failure.log','source_input_checksums':'checksums/source-input.sha256.json'})
                base=dataset+'/cases/'+entry['platform']['direction']+'/'+entry['case_id']+'/'
                archive=official if i<24 else local
                archive.writestr(base+'case.json',json.dumps(case));archive.writestr(base+'logs/target-failure.log','error\n');archive.writestr(base+'checksums/source-input.sha256.json',json.dumps({'aggregate_sha256':'a'*64}))
                cases.append(entry)
        value={'case_count':30,'cases':cases,'source_references':[{'dataset':d,'archive_path':str(p),'archive_sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for d,p in zip(datasets,archives)]}
        path=root/'fixed30.json';path.write_text(json.dumps(value));return path,value

    def load(self,path):
        return selection.load_fixed30(path,hashlib.sha256(path.read_bytes()).hexdigest(),path.parent)

    def test_order_and_real_dataset_are_preserved_for_all30(self):
        with tempfile.TemporaryDirectory() as directory:
            path,value=self.fixture(pathlib.Path(directory));rows=self.load(path)
            self.assertEqual([r['case']['case_id'] for r in rows],[c['case_id'] for c in value['cases']])
            self.assertTrue(all('local-failures' in r['archive'] for r in rows[24:]))
            self.assertTrue(all(r['group']=='official_fixed24' for r in rows[:24]))

    def test_changed_snapshot_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path,_=self.fixture(pathlib.Path(directory))
            with self.assertRaisesRegex(ValueError,'selection_sha256_mismatch'):selection.load_fixed30(path,'0'*64,path.parent)

    def test_duplicate_case_or_wrong_riscv_dataset_cannot_fall_back(self):
        for mutation in ['duplicate','dataset']:
            with self.subTest(mutation=mutation),tempfile.TemporaryDirectory() as directory:
                path,value=self.fixture(pathlib.Path(directory))
                if mutation=='duplicate':value['cases'][-1]['case_id']=value['cases'][0]['case_id']
                else:value['cases'][-1]['dataset']='buildbench-development-cases-v0.1'
                path.write_text(json.dumps(value))
                with self.assertRaises(ValueError):self.load(path)

    def test_archive_bytes_and_selected_log_identity_are_required(self):
        for mutation in ['archive','log']:
            with self.subTest(mutation=mutation),tempfile.TemporaryDirectory() as directory:
                path,value=self.fixture(pathlib.Path(directory))
                if mutation=='archive':value['source_references'][1]['archive_sha256']='0'*64
                else:value['cases'][-1]['target_failure_log_sha256']='0'*64
                path.write_text(json.dumps(value))
                with self.assertRaises(ValueError):self.load(path)

