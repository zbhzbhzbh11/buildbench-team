import http.server
import json
import pathlib
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from test_hosted_chat import chat_response,TOOLS
from src.provider import provider_from_environment


class OfficialDeadline(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=pathlib.Path(self.temp.name)
        (self.root/'token').write_text('synthetic');self.env={'BB_MODEL_BASE_URL':'http://127.0.0.1:9999/v1','BB_MODEL_NAME':'literal','BB_MODEL_TOKEN_FILE':str(self.root/'token')}

    def test_dripping_response_cannot_extend_absolute_model_deadline(self):
        from src.deadline import Deadline,DeadlineExpired
        requests=[]
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_POST(self):
                requests.append(1);self.rfile.read(int(self.headers['Content-Length']))
                raw=json.dumps(chat_response()).encode();self.send_response(200);self.send_header('Content-Length',str(len(raw)));self.end_headers()
                try:
                    for b in raw:self.wfile.write(bytes([b]));self.wfile.flush();time.sleep(.03)
                except (BrokenPipeError,ConnectionResetError):pass
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        self.env['BB_MODEL_BASE_URL']='http://127.0.0.1:%d/v1'%server.server_port
        provider=provider_from_environment(None,self.root/'trace',self.env,deadline=Deadline(3));provider.timeout=.18
        start=time.monotonic()
        with self.assertRaises(DeadlineExpired):provider.request([{'role':'user','content':'fixture'}],TOOLS,'fixture')
        self.assertLess(time.monotonic()-start,1);self.assertEqual(len(requests),1)

    def test_duplicate_id_from_previous_turn_and_invalid_tools_are_never_dispatched(self):
        for name,args in [('unknown','{}'),('finish','{"summary":2}'),('finish','{"summary":"ok","extra":true}')]:
            provider=provider_from_environment(None,self.root/'trace',self.env)
            with patch.object(provider,'http',return_value=chat_response(name,args)):
                with self.assertRaises(ValueError):provider.request([{'role':'user','content':'fixture'}],TOOLS,'fixture')
        provider=provider_from_environment(None,self.root/'trace',self.env)
        with patch.object(provider,'http',return_value=chat_response()):
            first=provider.request([{'role':'user','content':'fixture'}],TOOLS,'fixture')
            items=[{'role':'user','content':'fixture'},*first['output'],{'type':'function_call_output','call_id':'tool-1','output':'ok'}]
            with self.assertRaisesRegex(ValueError,'duplicate_call_id'):provider.request(items,TOOLS,'fixture')

    def test_missing_or_duplicate_tool_results_fail_before_http(self):
        from src.hosted_chat import chat_messages
        assistant={'type':'chat_assistant','message':chat_response()['choices'][0]['message']}
        out={'type':'function_call_output','call_id':'tool-1','output':'ok'}
        for items in [[assistant],[assistant,out,out]]:
            with self.assertRaises(ValueError):chat_messages(items)
