import unittest
from tools.evident_eval import website_r1_agent as a

CONFIG=dict(agent_version='0.1.16',agent_source_commit='4584057342d0ca7840ac5708fd30ce7021db98ae',
 package_sha256='3017a6cf38ccd37de41de205d1ec167b12bdb9743c29c55521fd9c3ade5896a1')
BINDING=dict(ready=True,initial_log_bytes=2370517311,initial_log_delivery='original_bytes',
 initial_log_sha256='a'*64,agent_log_sha256='a'*64)

class StreamingIdentity(unittest.TestCase):
 def test_exact_new_package_admits_full_libyuv(self):
  self.assertEqual(a.validate(CONFIG)['zip_bytes'],2209056)
  self.assertTrue(a.validate_input_log(BINDING,CONFIG))
 def test_legacy_limit_unchanged(self):
  with self.assertRaisesRegex(ValueError,'original_log_size'):a.validate_input_log(BINDING)
 def test_new_version_label_does_not_raise_limit(self):
  for key,value in [('package_sha256','b'*64),('agent_source_commit','b'*40)]:
   with self.subTest(key=key),self.assertRaisesRegex(ValueError,'identity'):
    a.validate_input_log(BINDING,{**CONFIG,key:value})
 def test_new_limit_still_bounded_and_full_input_required(self):
  with self.assertRaisesRegex(ValueError,'original_log_size'):
   a.validate_input_log({**BINDING,'initial_log_bytes':3*1024**3+1},CONFIG)
  with self.assertRaisesRegex(ValueError,'original_log_tool_access'):
   a.validate_input_log({**BINDING,'initial_log_delivery':'excerpt'},CONFIG)

if __name__=='__main__':unittest.main()
