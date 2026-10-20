"""Real HTTP failures must remain bounded, attributable and secret-free."""
import contextlib
import http.server
import io
import json
import pathlib
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from src.deadline import Deadline
from src.hosted_chat import HostedChatProvider, HostedModelError


class HostedDiagnostics(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=pathlib.Path(self.temp.name)
        self.secret='synthetic-private-token-NEVER-PRINT'
        (self.root/'token').write_text(self.secret)
        self.body=json.dumps({'error':{'code':'upstream_incomplete_response','type':'upstream_error',
            'message':'usage missing; '+self.secret+' PRIVATE_SOURCE_CONTENT'}}).encode()
        self.drip=False;self.calls=0
        owner=self
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']));owner.calls+=1
                self.send_response(502)
                self.send_header('x-request-id','fixture-trace-123')
                self.send_header('x-correlation-id',owner.secret)
                self.send_header('Content-Length',str(len(owner.body)))
                self.end_headers()
                try:
                    if owner.drip:
                        for byte in owner.body:
                            self.wfile.write(bytes([byte]));self.wfile.flush();time.sleep(.05)
                    else:self.wfile.write(owner.body)
                except (BrokenPipeError,ConnectionResetError):pass
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        self.provider=HostedChatProvider({
            'BB_MODEL_BASE_URL':'http://127.0.0.1:%d/v1'%server.server_port,
            'BB_MODEL_NAME':'fixture','BB_MODEL_TOKEN_FILE':str(self.root/'token')
        },self.root/'trace',Deadline(10))

    def fail_request(self):
        stdout=io.StringIO()
        with contextlib.redirect_stdout(stdout):
            with self.assertRaises(HostedModelError) as caught:
                self.provider.request([{'role':'user','content':'PRIVATE_SOURCE_CONTENT'}],[],'fixture')
        self.assertEqual(caught.exception.http_status,502)
        record=json.loads(next((self.root/'trace').glob('*.json')).read_text())
        self.assertIn('http_error_diagnostic',record)
        self.assertIn('[model-diagnostic]',stdout.getvalue())
        combined=stdout.getvalue()+json.dumps(record)+str(caught.exception)
        self.assertNotIn(self.secret,combined)
        self.assertNotIn('PRIVATE_SOURCE_CONTENT',combined)
        self.assertEqual(record['http_call'],1)
        self.assertGreaterEqual(record['elapsed_seconds'],0)
        self.assertEqual(self.calls,1)
        with self.assertRaisesRegex(HostedModelError,'hosted_previous_request_failed'):
            self.provider.request([{'role':'user','content':'fixture'}],[],'fixture')
        self.assertEqual(self.calls,1)
        return record

    def test_real_502_has_safe_codes_request_id_and_stdout_without_raw_body(self):
        record=self.fail_request();error=record['http_error_diagnostic']
        self.assertEqual(error['code'],'upstream_incomplete_response')
        self.assertEqual(error['type'],'upstream_error')
        self.assertEqual(error['request_ids'],{'x-request-id':'fixture-trace-123'})
        self.assertIn('usage',error['message_categories'])
        self.assertEqual(record['request_messages'][0]['content_bytes'],22)
        self.assertEqual(record['request_messages'][0]['role'],'user')

    def test_error_body_is_bounded_and_non_json_is_not_printed(self):
        self.body=b'PRIVATE_SOURCE_CONTENT'+b'x'*20000
        record=self.fail_request();error=record['http_error_diagnostic']
        self.assertEqual(error['body_bytes_read'],8193)
        self.assertTrue(error['body_truncated'])
        self.assertEqual(error['body_format'],'non_json_or_truncated')

    def test_upstream_status_in_message_survives_without_free_text(self):
        self.body=json.dumps({'error':{'code':'upstream_rejected',
            'message':'Upstream returned HTTP 429; '+self.secret+' PRIVATE_SOURCE_CONTENT'}}).encode()
        record=self.fail_request()
        self.assertEqual(record['http_error_diagnostic'].get('message_http_statuses'),[429])

    def test_structured_upstream_status_is_recorded_as_integer_only(self):
        self.body=json.dumps({'error':{'code':'upstream_rejected','upstream_status':400,
            'message':self.secret+' PRIVATE_SOURCE_CONTENT'}}).encode()
        record=self.fail_request()
        self.assertEqual(record['http_error_diagnostic'].get('upstream_status'),400)

    def test_dripping_error_body_cannot_extend_existing_request_deadline(self):
        self.drip=True;self.provider.timeout=.2
        started=time.monotonic();record=self.fail_request()
        self.assertLess(time.monotonic()-started,1.5)
        self.assertEqual(record['http_error_diagnostic']['body_read'],'unavailable')

    def test_success_metadata_describes_extensions_and_tool_sizes_without_content(self):
        response={'choices':[{'finish_reason':'stop','message':{
            'role':'assistant','content':'PRIVATE_SOURCE_CONTENT','reasoning_content':self.secret,
            'tool_calls':None,'provider_extension':'PRIVATE_SOURCE_CONTENT'}}],
            'usage':{'prompt_tokens':12,'completion_tokens':3}}
        stdout=io.StringIO()
        with patch.object(self.provider,'http',return_value=response),contextlib.redirect_stdout(stdout):
            self.provider.request([{'role':'user','content':'PRIVATE_SOURCE_CONTENT'}],[],'fixture')
        record=json.loads(next((self.root/'trace').glob('*.json')).read_text())
        self.assertIn('response_message',record)
        self.assertEqual(record['response_message']['reasoning_bytes'],len(self.secret))
        self.assertEqual(record['response_message']['unknown_field_count'],1)
        self.assertNotIn(self.secret,stdout.getvalue())
        self.assertNotIn('PRIVATE_SOURCE_CONTENT',stdout.getvalue())


if __name__=='__main__':unittest.main()
