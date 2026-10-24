import io,json,time,unittest,urllib.error
from src.http_error_evidence import capture_http_error
class Errors(unittest.TestCase):
 def test_E06_three_adapters_transport_and_parse_flags(self):
  import pathlib,tempfile
  from test_transaction_matrix import Matrix
  for kind in ('responses','official','local'):
   for failure in ('timeout','disconnect','invalid_payload'):
    with self.subTest(kind=kind,failure=failure),tempfile.TemporaryDirectory() as tmp:
     calls=[]
     def transport(raw):
      calls.append(raw)
      if failure=='timeout':raise TimeoutError('synthetic timeout')
      if failure=='disconnect':raise ConnectionResetError('synthetic disconnect')
      return None
     p,_=Matrix().provider(pathlib.Path(tmp),kind,transport);p.retries=0
     with self.assertRaises(Exception):p.request([dict(role='user',content='fixture')],[],'fixture')
     self.assertEqual(len(calls),1)
     fact=json.loads(next((pathlib.Path(tmp)/'wire').glob('*-error.json')).read_text())
     self.assertEqual(fact['http_response_received'],failure=='invalid_payload')
     self.assertEqual(fact['model_payload_received'],failure=='invalid_payload')
     self.assertIsNone(fact['http_status'])
 def test_E04_standard_stream_read_exception_is_secondary(self):
  import socket,http.client
  from unittest.mock import patch
  left,right=socket.socketpair()
  try:
   right.sendall(b'HTTP/1.1 400 Bad\r\nContent-Length: 1\r\n\r\n')
   response=http.client.HTTPResponse(left);response.begin()
   with patch.object(http.client.HTTPResponse,'read1',side_effect=OSError('fixture')):
    value=capture_http_error(self.error(response),remaining_seconds=.1,redact_values=())
   self.assertEqual(value['http_status'],400);self.assertEqual(value['capture_error'],'OSError');self.assertTrue(response.isclosed())
  finally:left.close();right.close()
 def test_E02_audit_failures_preserve_exact_original_http_error(self):
  import pathlib,tempfile
  from unittest.mock import patch
  from test_transaction_matrix import Matrix
  for kind in ('responses','official','local'):
   for failure in ('ledger','serialization','headers'):
    with self.subTest(kind=kind,failure=failure),tempfile.TemporaryDirectory() as tmp:
     error=self.error(io.BytesIO(b'body'));calls=[];patches=[]
     def transport(raw):
      calls.append(raw)
      if failure=='ledger':p=patch.object(ledger,'load',side_effect=OSError('unavailable'))
      elif failure=='serialization':p=patch('src.provider.json.dumps',side_effect=TypeError('unserializable'))
      else:
       class Headers(dict):
        def get(self,*args):raise ValueError('bad header')
       error.headers=Headers({'x':'y'});p=patch.object(ledger,'load',wraps=ledger.load)
      p.start();patches.append(p);raise error
     provider,ledger=Matrix().provider(pathlib.Path(tmp),kind,transport)
     try:
      with self.assertRaises(urllib.error.HTTPError) as caught:provider.request([dict(role='user',content='fixture')],[],'fixture')
      self.assertIs(caught.exception,error);self.assertEqual(len(calls),1)
     finally:
      for p in patches:p.stop()
 def error(self,body):return urllib.error.HTTPError('https://fixture.invalid',400,'bad',{'x-request-id':'abc','Set-Cookie':'secret'},body)
 def test_E01_E02_E03_E05_bounded_redacted(self):
  for raw in (b'',b'not json',b'{broken',b'\xff\xfe',json.dumps({'error':{'message':'synthetic-private-value','code':'bad'}}).encode(),b'x'*65536,b'x'*65537,b'x'*70000):
   value=capture_http_error(self.error(io.BytesIO(raw)),remaining_seconds=1,redact_values=('synthetic-private-value',))
   self.assertEqual(value['http_status'],400);self.assertNotIn('synthetic-private-value',json.dumps(value));self.assertNotIn('Set-Cookie',json.dumps(value))
   self.assertLessEqual(len(value.get('body','').encode()),65536)
   self.assertEqual(value['truncated'],len(raw)>65536)
 def test_E04_unknown_stream_never_read(self):
  class Unsafe:
   def close(self):pass
   def read(self,*a):raise AssertionError('blocking stream must not be read')
  v=capture_http_error(self.error(Unsafe()),remaining_seconds=1,redact_values=())
  self.assertEqual(v['capture_error'],'unbounded_stream')
 def test_E04_deadline(self):
  v=capture_http_error(self.error(io.BytesIO(b'body')),remaining_seconds=0,redact_values=())
  self.assertEqual(v['capture_error'],'deadline_exhausted')

 def test_E04_actual_httpresponse_deadline(self):
  import socket,http.client
  left,right=socket.socketpair()
  try:
   right.sendall(b'HTTP/1.1 400 Bad\r\nContent-Length: 100\r\n\r\n')
   response=http.client.HTTPResponse(left);response.begin()
   start=time.monotonic()
   value=capture_http_error(self.error(response),remaining_seconds=.03,redact_values=())
   self.assertLess(time.monotonic()-start,.3)
   self.assertEqual(value['capture_error'],'deadline_exhausted')
   self.assertTrue(response.isclosed())
   response.close()
  finally:left.close();right.close()
 def test_E04_slow_chunks_do_not_reset_deadline(self):
  import socket,http.client,threading
  left,right=socket.socketpair();stop=threading.Event()
  right.sendall(b'HTTP/1.1 400 Bad\r\nContent-Length: 10000\r\n\r\n')
  response=http.client.HTTPResponse(left);response.begin()
  def drip():
   while not stop.wait(.01):
    try:right.sendall(b'x')
    except OSError:return
  writer=threading.Thread(target=drip);writer.start()
  try:
   start=time.monotonic();value=capture_http_error(self.error(response),remaining_seconds=.04,redact_values=())
   self.assertLess(time.monotonic()-start,.3,'declared scheduler tolerance 260ms')
   self.assertEqual(value['capture_error'],'deadline_exhausted');self.assertTrue(response.isclosed())
  finally:
   stop.set();writer.join(.3);left.close();right.close()
  self.assertFalse(writer.is_alive())
 def test_E05_nested_and_query_credentials(self):
  from src.http_error_evidence import scrub
  text=json.dumps({'nested':{'url':'https://example.invalid/?token=canary-query','Authorization':'Bearer canary-auth','password':'canary-password'}})
  clean=scrub(text,())
  for secret in ('canary-query','canary-auth','canary-password'):self.assertNotIn(secret,clean)
 def test_E04_chunked_header_or_trailer_not_consumed(self):
  import socket,http.client
  for body in (b'',b'1\r\nx\r\n0\r\nX-Slow:'):
   with self.subTest(body=body):
    left,right=socket.socketpair()
    try:
     right.sendall(b'HTTP/1.1 400 Bad\r\nTransfer-Encoding: chunked\r\n\r\n'+body)
     response=http.client.HTTPResponse(left);response.begin();start=time.monotonic()
     value=capture_http_error(self.error(response),remaining_seconds=.03,redact_values=())
     self.assertLess(time.monotonic()-start,.3);self.assertEqual(value['capture_error'],'unbounded_chunked_stream');self.assertTrue(response.isclosed());self.assertNotIn('body',value)
    finally:left.close();right.close()
 def test_E01_E05_E07_all_provider_exits(self):
  import pathlib,tempfile
  from src.provider import Provider,provider_from_environment
  from src.budget import Ledger
  from src.controller import specs
  secret='synthetic-private-value'
  with tempfile.TemporaryDirectory() as tmp:
   root=pathlib.Path(tmp);token=root/'token';token.write_text(secret)
   for kind in ('responses','official','local'):
    for code in (400,401,429,500,503):
     out=root/(kind+str(code));ledger=Ledger(out/'ledger.json')
     if kind=='responses':p=Provider(secret,ledger,out/'wire',usage_only=True)
     else:
      env=dict(BB_MODEL_BASE_URL='http://model-gateway:8000/v1' if kind=='official' else 'https://api.deepseek.com/v1',BB_MODEL_NAME='alias' if kind=='official' else 'deepseek-flash',BB_MODEL_TOKEN_FILE=str(token))
      if kind=='local':env['BB_MODEL_PROVIDER']='deepseek'
      p=provider_from_environment(ledger,out/'wire',env)
     calls=[]
     def transport(raw):
      calls.append(raw)
      raise urllib.error.HTTPError('https://fixture.invalid',code,'token='+secret,{'x-request-id':secret},io.BytesIO(json.dumps({'error':{'message':secret}}).encode()))
     p.transport=transport
     with self.assertRaises(urllib.error.HTTPError) as raised:p.request([dict(role='user',content='fixture')],specs(['finish']),'fixture')
     self.assertEqual(raised.exception.code,code);self.assertNotIn(secret,str(raised.exception))
     self.assertEqual(len(calls),1)
     text=next((out/'wire').glob('*-error.json')).read_text();self.assertNotIn(secret,text)
     fact=json.loads(text);self.assertTrue(fact['http_response_received']);self.assertFalse(fact['model_payload_received']);self.assertFalse(fact['usage_known'])
