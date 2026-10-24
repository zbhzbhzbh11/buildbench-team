"""Best-effort HTTP evidence; never retry, spawn a reader, or mask HTTP errors."""
import http.client
import io
import json
import re
import socket
import time
import urllib.error

LIMIT=65536

def scrub(text,secrets):
 for secret in secrets:
  if secret:text=text.replace(secret,'[REDACTED]')
 text=re.sub(r'(?i)(authorization|cookie|password|api[_-]?key|(?:access[_-]?|refresh[_-]?)?token|credential|secret)\s*[\"\s:=]+[^\r\n,}]*',r'\1=[REDACTED]',text)
 text=re.sub(r'(?i)Bearer\s+\S+','Bearer [REDACTED]',text)
 return re.sub(r'\bsk-[\w-]+','[REDACTED]',text)

def capture_http_error(exc,*,remaining_seconds,redact_values):
 result=dict(http_status=exc.code,http_response_received=True,model_payload_received=False,truncated=False)
 deadline=time.monotonic()+max(0,remaining_seconds)
 stream=getattr(exc,'fp',None);sock=None;previous=None
 try:
  if remaining_seconds<=0:raise TimeoutError('deadline_exhausted')
  if exc.headers:
   for name in ('x-request-id','request-id','content-type'):
    value=exc.headers.get(name)
    if value:result[name]=scrub(str(value),redact_values)[:160]
  if type(stream) is io.BytesIO:reader=stream.read
  elif type(stream) is http.client.HTTPResponse:
   # Chunk framing can internally read multiple lines/recv calls in read1;
   # a per-recv timeout cannot prove a total bound. Do not consume that stream.
   if stream.chunked:
    result['capture_error']='unbounded_chunked_stream';return result
   candidate=getattr(getattr(getattr(stream,'fp',None),'raw',None),'_sock',None)
   if not isinstance(candidate,socket.socket):
    result['capture_error']='unbounded_stream';return result
   sock=candidate;previous=sock.gettimeout();reader=stream.read1
  else:
   result['capture_error']='unbounded_stream';return result
  chunks=[];size=0
  while size<LIMIT+1:
   remaining=deadline-time.monotonic()
   if remaining<=0:raise TimeoutError('deadline_exhausted')
   if sock:sock.settimeout(remaining)
   data=reader(min(4096,LIMIT+1-size))
   if not data:break
   chunks.append(data);size+=len(data)
  raw=b''.join(chunks);result['truncated']=len(raw)>LIMIT
  # A truncated credential may not be recognizable: withhold truncated body.
  if result['truncated']:
   result['capture_error']='truncated_body_withheld';return result
  text=raw.decode('utf-8',errors='replace')
  text=scrub(text,redact_values)
  if time.monotonic()>deadline:raise TimeoutError('deadline_exhausted')
  result['body']=text.encode()[:LIMIT].decode('utf-8',errors='ignore')
  try:
   obj=json.loads(text);error=obj.get('error',{}) if isinstance(obj,dict) else {}
   if isinstance(error,dict):
    for key in ('code','type','param'):
     if isinstance(error.get(key),(str,int)):result['error_'+key]=str(error[key])[:160]
  except (ValueError,TypeError):result['body_format']='non_json'
 except Exception as error:
  result.pop('body',None);result['capture_error']='deadline_exhausted' if isinstance(error,TimeoutError) else type(error).__name__
 finally:
  if sock:
   try:sock.settimeout(previous)
   except OSError:pass
  # Only close known standard streams; arbitrary user streams may block in close.
  if type(stream) in (io.BytesIO,http.client.HTTPResponse):
   try:stream.close()
   except Exception:pass
 return result
