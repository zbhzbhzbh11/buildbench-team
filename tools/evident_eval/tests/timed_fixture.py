"""Offline synthetic fixture only; never loaded by the production CLI."""
import hashlib,json,pathlib,subprocess,sys,time,urllib.error
from tools.evident_eval.timed_agent import execute

job=json.loads(pathlib.Path(sys.argv[1]).read_text());job['started_monotonic']=float(sys.argv[2]);root=pathlib.Path(job['workspace']);mode=job['fixture_mode']
sys.path.insert(0,job['agent_root'])
from src.provider import Provider
from src.file_tools import Files
count=0
def transport(raw):
    global count
    count+=1;(root/'requests').write_text(str(count))
    if mode=='slow-response':time.sleep(3)
    if mode=='retry':raise OSError('synthetic transport error')
    if mode=='http429':raise urllib.error.HTTPError('http://offline-fixture',429,'synthetic',None,None)
    path='payload' if mode=='real-delivery' else 'probe'
    if count==1:name,args='get_file_content_tool',{'file_path':path}
    elif count==2:name,args='modify_file_tool',{'file_path':path,'new_content':'good\n' if mode=='real-delivery' else 'fixed\n','expected_hash':hashlib.sha256((root/'work/repo'/path).read_bytes()).hexdigest()}
    else:name,args='check_build_result',{}
    return {'status':'completed','output':[{'type':'function_call','name':name,'arguments':json.dumps(args),'call_id':str(count)}],'usage':{'input_tokens':1,'output_tokens':1}}

if mode=='slow-tool':
    original=Files.read
    def slow(*args,**kwargs):time.sleep(3);return original(*args,**kwargs)
    Files.read=slow
if mode=='slow-write':
    from src import file_tools
    real_os=file_tools.os
    class SlowWrite:
        def __getattr__(self,name):return getattr(real_os,name)
        def fsync(self,fd):time.sleep(3);return real_os.fsync(fd)
    file_tools.os=SlowWrite()
class Builder:
    contract={}
    def __call__(self,candidate):
        if mode=='slow-build':
            child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(20)']);(root/'build-pid').write_text(str(child.pid));child.wait()
        return {'candidate_hash':candidate,'status':'success','artifacts':['synthetic'],'package_build_status':'succeeded'}
def exporter(workspace,dest):
    dest.mkdir();(dest/'delivered').write_bytes((root/'work/repo/probe').read_bytes())
    return {'status':'verified','fixture_only':True}
if mode=='real-delivery':
    from tools.evident_eval.delivery import DeliveryBuilder
    from tools.evident_eval.source import export_worktree
    factory=lambda:DeliveryBuilder(root,job['fixture_contract'],root/'run',execution_template=job['fixture_execution'],allowed_case_ids=['toy-delivery'])
    execute(job,'offline-fixture',provider_factory=lambda ledger:Provider('offline-fixture',ledger,root/'output/wire',transport=transport,retries=2),builder_factory=factory,exporter=export_worktree)
else:execute(job,'offline-fixture',provider_factory=lambda ledger:Provider('offline-fixture',ledger,root/'output/wire',transport=transport,retries=2),builder_factory=Builder,exporter=exporter)
