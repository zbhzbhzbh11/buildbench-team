import json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from src.budget import Ledger,BudgetError
from src.runtime_config import RuntimeConfig

class UncappedLedgerTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)/'ledger.json'
 def reserve(self,l):return l.reserve('deepseek','case1',1000000,16000,2,8,'fixture price')
 def test_uncapped_records_expensive_request(self):
  l=Ledger(self.path,max_cny=None,max_attempts=10);a=self.reserve(l);l.settle(a,{'prompt_tokens':2000000,'completion_tokens':1000})
  s=l.summary();self.assertIsNone(s['limits']['max_cny']);self.assertGreater(s['known_cny'],2);self.assertFalse(s['budget_exhausted'])
  self.assertTrue(l.preview('deepseek','case1',1000000,16000,2,8,'fixture price')['fits'])
  self.assertIsNone(l.preview('deepseek','case1',1,512,2,8,'fixture price')['remaining_cny'])
 def test_explicit_uncapped_preserves_existing_charge_id_and_records(self):
  l=Ledger(self.path,max_cny=10,max_attempts=10);a=self.reserve(l);l.settle(a,{'prompt_tokens':100,'completion_tokens':10});before=json.loads(self.path.read_text())
  l=Ledger(self.path,max_cny=None,max_attempts=10);after=json.loads(self.path.read_text())
  self.assertEqual(before['ledger_id'],after['ledger_id']);self.assertEqual(before['records'],after['records']);self.assertIsNone(after['limits']['max_cny'])
  self.assertEqual(after['cost_limit_changes'][-1]['previous_max_cny'],'10');self.assertEqual(after['cost_limit_changes'][-1]['retained_records'],1)
 def test_unknown_stays_charged_and_http_limit_remains(self):
  l=Ledger(self.path,max_cny=None,max_attempts=1);a=self.reserve(l);l.settle(a,error='timeout');s=l.summary()
  self.assertEqual(s['unknown_attempts'],1);self.assertGreater(s['unknown_reserved_cny'],0)
  with self.assertRaises(BudgetError):self.reserve(l)
 def test_can_tighten_uncapped_later(self):
  Ledger(self.path,max_cny=None,max_attempts=10);l=Ledger(self.path,max_cny=1,max_attempts=10)
  self.assertEqual(l.summary()['limits']['max_cny'],'1')
  with self.assertRaises(BudgetError):self.reserve(l)

class LocalConfigTests(unittest.TestCase):
 def env(self,**more):return {'BB_AGENT_ALLOW_NETWORK':'1','BB_AGENT_PROVIDER':'deepseek','DEEPSEEK_API_KEY':'synthetic-key','BB_AGENT_INPUT_CNY_PER_M':'2','BB_AGENT_OUTPUT_CNY_PER_M':'8','BB_AGENT_PRICING_BASIS':'fixture',**more}
 def test_local_default_uncapped_and_early_stall_stop(self):
  with patch.dict(os.environ,self.env(),clear=True):c=RuntimeConfig.from_env()
  self.assertIsNone(c.max_cny);self.assertEqual(c.repeated_action_limit,3);self.assertEqual(c.transport_retries,0)
 def test_explicit_unlimited_and_finite_option(self):
  for value,expected in [('unlimited',None),('2.5',2.5)]:
   with patch.dict(os.environ,self.env(BB_AGENT_MAX_CNY=value),clear=True):self.assertEqual(RuntimeConfig.from_env().max_cny,expected)
 def test_invalid_cap_not_silently_unlimited(self):
  for value in ['NaN','inf','0','-2','oops']:
   with self.subTest(value=value),patch.dict(os.environ,self.env(BB_AGENT_MAX_CNY=value),clear=True),self.assertRaises(Exception):RuntimeConfig.from_env()

class ProgressSignatureTests(unittest.TestCase):
 def signature(self,action,receipt):
  from src.progress_guard import signature
  return signature([action],[receipt])
 def test_changed_inquiry_wording_is_same_read(self):
  r={'ok':True,'content':'int v;','sha256':'a','offset':0}
  self.assertEqual(self.signature({'action':'read_file','path':'input/v.c','inquiry':{'purpose':'A'}},r),self.signature({'action':'read_file','path':'input/v.c','inquiry':{'purpose':'B'}},r))
 def test_new_page_or_current_source_is_progress(self):
  a={'action':'read_file','path':'input/v.c'};r={'ok':True,'content':'first','sha256':'a','offset':0}
  self.assertNotEqual(self.signature(a,r),self.signature(a,{**r,'offset':100,'content':'next'}));self.assertNotEqual(self.signature(a,r),self.signature(a,{**r,'sha256':'b'}))
 def test_same_error_with_new_failed_guess_is_same_stall(self):
  r={'ok':False,'error':'source_quote_mismatch: copy exact text at the cited offset'}
  self.assertEqual(self.signature({'action':'apply_edits','analysis':{'source_claims':[{'offset':8}]}},r),self.signature({'action':'apply_edits','analysis':{'source_claims':[{'offset':9}]}},r))
 def test_different_error_condition_or_edit_result_is_progress(self):
  a={'action':'apply_edits'}
  self.assertNotEqual(self.signature(a,{'ok':False,'error':'bad','condition_sha256':'a'}),self.signature(a,{'ok':False,'error':'bad','condition_sha256':'b'}))
  self.assertNotEqual(self.signature(a,{'ok':True,'candidate_sha256':'a'}),self.signature(a,{'ok':True,'candidate_sha256':'b'}))

 def test_overlapping_log_windows_cannot_fake_new_facts(self):
  from src.progress_guard import facts
  first=facts([{'action':'read_log_window','start':1}], [{'ok':True,'kind':'log','path':'input/initial-build.log','text':'1: first\n2: second\n'}])
  second=facts([{'action':'read_log_window','start':2}], [{'ok':True,'kind':'log','path':'input/initial-build.log','text':'2: second\n'}])
  self.assertTrue(set(second).issubset(first))

 def test_regrouping_known_directory_and_log_calls_is_not_progress(self):
  from src.progress_guard import facts
  a={'action':'list_files','prefix':'input'};ar={'ok':True,'files':['input/a.c'],'complete':True}
  b={'action':'read_log_window','start':1};br={'ok':True,'kind':'log','path':'input/initial-build.log','text':'1: error\n'}
  known=set(facts([a],[ar])+facts([b],[br]))
  self.assertTrue(set(facts([b,a],[br,ar])).issubset(known))

 def test_restoring_projected_out_source_rights_is_progress(self):
  from src.progress_guard import gains_observation
  page={'input/v.c':{'sha256':'current','ranges':[(0,10)]}}
  self.assertTrue(gains_observation({},page))
  self.assertFalse(gains_observation(page,page))
  self.assertFalse(gains_observation(page,{}))
  self.assertTrue(gains_observation(page,{'input/v.c':{'sha256':'current','ranges':[(0,20)]}}))
class ProgressLoopTests(unittest.TestCase):
 from src.tests import test_direct_controller as fixture
 setUp=fixture.DirectTests.setUp
 run_script=fixture.DirectTests.run_script
 edit=fixture.DirectTests.edit

 def test_changed_purpose_cannot_keep_paid_loop_running(self):
  script=[{'action':'read_file','path':'input/value.c','inquiry':{'purpose':word}} for word in ('inspect A','inspect B','inspect C','inspect D')]
  report,provider,_=self.run_script(script+[{'action':'finish'}],repeated_action_limit=2)
  self.assertEqual(report['termination']['kind'],'no_progress');self.assertLess(len(provider.bodies),len(script)+1)

 def test_normal_pagination_reaches_finish(self):
  script=[{'action':'read_file','path':'input/value.c','offset':offset,'limit':4} for offset in (0,4,8)]
  report,_,_=self.run_script(script+[{'action':'finish'}],repeated_action_limit=1)
  self.assertEqual(report['termination']['kind'],'model_finished')

 def test_source_rereads_after_context_projection_are_not_waste(self):
  paths=['input/a.c','input/b.c','input/c.c']
  for path in paths:(self.root/'work/repo'/path).write_bytes(b'/* filler */\n'*600)
  reads=[{'action':'read_file','path':path,'limit':4096} for path in paths]
  report,_,_=self.run_script([reads]+reads+[{'action':'finish'}],context_bytes=4096,
      repeated_action_limit=3,tokens=2000000)
  self.assertEqual(report['termination']['kind'],'model_finished')

 def test_repeated_equivalent_rejections_stop_before_finish(self):
  script=[self.edit(new=str(n)) for n in (2,3,4,5)]
  report,_,_=self.run_script(script+[{'action':'finish'}],repair_guards_enabled=True,repeated_action_limit=2)
  self.assertEqual(report['termination']['kind'],'no_progress');self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')

 def test_personal_main_keeps_metering_without_a_two_yuan_gate(self):
  from src.main import main
  from src.providers import Provider
  env={'BB_WORKSPACE':str(self.root),'BB_AGENT_ALLOW_NETWORK':'1','BB_AGENT_PROVIDER':'deepseek',
       'DEEPSEEK_API_KEY':'synthetic-only','BB_AGENT_INPUT_CNY_PER_M':'2','BB_AGENT_OUTPUT_CNY_PER_M':'8',
       'BB_AGENT_PRICING_BASIS':'offline fixture','BB_AGENT_TOKEN_LIMIT':'20000000','BB_AGENT_MAX_OUTPUT':'512'}
  def complete(provider,body):
   return provider.parse({'status':'completed','usage':{'input_tokens':1000001,'output_tokens':1},
       'output':[{'type':'function_call','call_id':'synthetic-finish','name':'finish','arguments':'{}'}]})
  with patch.dict(os.environ,env,clear=True),patch.object(Provider,'complete_prepared',complete):
   self.assertEqual(main(),0)
  report=json.loads((self.root/'output/runtime-state/run-report.json').read_text())
  self.assertIsNone(report['global_budget']['limits']['max_cny']);self.assertGreater(report['global_budget']['known_cny'],2)
  self.assertEqual(report['target_validation'],'not_run')

if __name__=='__main__':unittest.main()
