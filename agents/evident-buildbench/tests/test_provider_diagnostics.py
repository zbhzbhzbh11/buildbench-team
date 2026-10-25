import json,pathlib,tempfile,unittest,urllib.error,http.client
from unittest.mock import patch
from src.provider import Provider
from src.budget import Ledger


class ProviderDiagnostics(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=pathlib.Path(self.tmp.name)
    def provider(self,transport):return Provider('secret-key-fixture',Ledger(self.root/'ledger'),self.root/'wire',transport=transport,usage_only=True)
    def test_http_status_request_link_and_redaction_without_retries(self):
        calls=[]
        def transport(raw):
            calls.append(raw);raise urllib.error.HTTPError('https://example.invalid',429,'secret-key-fixture Authorization: Bearer leak',{'x-request-id':'server-123'},None)
        with self.assertRaises(urllib.error.HTTPError):self.provider(transport).request([],[],'toy')
        error=json.loads(next((self.root/'wire').glob('*-error.json')).read_text())
        self.assertEqual(error.get('http_status'),429)
        self.assertEqual(error.get('server_request_id'),'server-123')
        self.assertTrue(error.get('logical_request_id'));self.assertEqual(error.get('requested_model'),'deepseek-flash')
        self.assertIsNone(error.get('returned_model'));self.assertEqual(len(calls),1)
        self.assertNotIn('secret-key-fixture',json.dumps(error));self.assertNotIn('Bearer leak',json.dumps(error))
    def test_disconnect_has_no_invented_http_code(self):
        def transport(raw):raise http.client.RemoteDisconnected('connection closed')
        with self.assertRaises(http.client.RemoteDisconnected):self.provider(transport).request([],[],'toy')
        error=json.loads(next((self.root/'wire').glob('*-error.json')).read_text())
        self.assertIn('http_status',error);self.assertIsNone(error['http_status'])
        self.assertFalse(error['retry_scheduled'])
    def test_error_log_failure_preserves_original_exception(self):
        def transport(raw):raise urllib.error.HTTPError('https://example.invalid',500,'unavailable',{},None)
        p=self.provider(transport);original=pathlib.Path.write_text
        def fail_error(path,*args,**kwargs):
            if str(path).endswith('-error.json'):raise OSError('log unavailable')
            return original(path,*args,**kwargs)
        with patch.object(pathlib.Path,'write_text',fail_error),self.assertRaises(urllib.error.HTTPError):p.request([],[],'toy')


if __name__=='__main__':unittest.main()
