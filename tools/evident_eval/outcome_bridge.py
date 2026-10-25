"""One pre-target launcher connection: bounded local channel across Docker."""
import json,math,os,secrets,socket,tempfile,threading,time
from pathlib import Path
from .layered_official import audit

MAX=128*1024

class PhaseEnvironment(dict):
    """In-memory capability; an ambient environment variable alone cannot pass an FD."""
    pass

def phase_fds(environment):
    channel=getattr(environment,'outcome_socket',None)
    if channel is None:
        if 'EVIDENT_SUITE_OUTCOME_FD' in environment:raise ValueError('unowned_suite_outcome_fd')
        return ()
    if (not isinstance(channel,socket.socket) or channel.family!=socket.AF_UNIX or
        channel.type!=socket.SOCK_STREAM or channel.fileno()<3 or
        environment.get('EVIDENT_SUITE_OUTCOME_FD')!=str(channel.fileno())):
        raise ValueError('invalid_suite_outcome_socket')
    channel.getpeername()
    return (channel.fileno(),)

def frame(sock,value):
    raw=json.dumps(value,separators=(',',':')).encode()
    if len(raw)>MAX:raise ValueError('bridge_frame_limit')
    sock.sendall(len(raw).to_bytes(4,'big')+raw)


def read(sock,deadline=None,cancel=lambda:False):
    def exact(count):
        data=b''
        while len(data)<count:
            if cancel():raise InterruptedError('bridge_read_cancelled')
            if deadline is not None and time.monotonic()>=deadline:raise TimeoutError('bridge_read_deadline')
            try:part=sock.recv(count-len(data))
            except socket.timeout:continue
            if not part:raise EOFError()
            data+=part
        return data
    n=int.from_bytes(exact(4),'big')
    if not 0<n<=MAX:raise ValueError('bridge_frame_limit')
    return json.loads(exact(n))


def validate_fact(fact,identity):
    from .build_evidence import validate_identity,validate_outcome,RULE_VERSION,RULE_HASH
    from .layered_official import ENTRY
    entry=identity.get('build_entry',ENTRY)
    expected=dict(schema_version=1,case_id=identity['case_id'],build_request_id=identity['build_id'],
        round=identity.get('round',1),origin=identity['origin'],candidate_hash=identity['candidate_hash'],
        environment_id=identity['environment'],image_digest=identity.get('image','synthetic-unregistered'),
        entry_path=entry['path'],entry_sha256=entry['sha256'])
    validate_identity(expected)
    if not isinstance(fact,dict) or fact.get('identity')!=expected:raise ValueError('bridge_fact_identity')
    for key in ('result_known','outcome_observed_by_supervisor','outcome_received_by_host','receipt_persisted'):
        if type(fact.get(key)) is not bool:raise ValueError('bridge_fact_boolean')
    if fact.get('rule_version')!=RULE_VERSION or fact.get('rule_hash')!=RULE_HASH:raise ValueError('bridge_fact_rule')
    if fact.get('control_state') not in ('none','timeout','cancelled'):raise ValueError('bridge_fact_control')
    if fact['result_known']:
        validate_outcome(fact,expected)
        if fact.get('resolution_status')!='resolved' or not fact['outcome_received_by_host']:
            raise ValueError('bridge_fact_not_received')
    elif fact.get('resolution_status')=='outcome_conflict':
        from .build_evidence import resolve_outcomes,PROCESS_FIELDS,MAX_RAW_RECORDS
        evidence=fact.get('evidence')
        if (fact.get('exit_code') is not None or fact.get('signal') is not None or
            fact.get('launch_state')!='started' or fact.get('terminal_kind') not in ('exit','signal','unknown') or
            not fact['outcome_observed_by_supervisor'] or
            fact.get('difference_fields')!=['terminal_kind','exit_code','signal'] or
            type(evidence) is not list or not 2<=len(evidence)<=MAX_RAW_RECORDS or
            len(json.dumps(fact,separators=(',',':')).encode())>MAX):
            raise ValueError('bridge_conflict_shape')
        binding={key:fact.get(key) for key in (*PROCESS_FIELDS,'target_started_at')}
        for item in evidence:
            if (not isinstance(item,dict) or set(item)!={'source','sha256','payload'} or
                type(item['source']) is not str or not 0<len(item['source'])<=256):
                raise ValueError('bridge_conflict_source')
            leaf=validate_outcome(item['payload'],expected,binding)
            if not leaf['result_known'] or 'evidence' in leaf or leaf.get('resolution_status')=='outcome_conflict':
                raise ValueError('bridge_conflict_leaf')
        resolved=resolve_outcomes(evidence,expected,binding)
        if resolved['rejected'] or resolved['resolution_status']!='outcome_conflict':
            raise ValueError('bridge_conflict_evidence')
    elif (fact.get('exit_code') is not None or fact.get('signal') is not None or
          fact.get('terminal_kind')!='unknown' or fact['outcome_observed_by_supervisor'] or
          fact.get('launch_state') not in ('not_started','started','unknown')):
        raise ValueError('bridge_unknown_with_fact')
    return fact


def diagnostic_projection(diagnostics):
    return {k:diagnostics[k] for k in ('schema_version','case_id','status','target_arch','execution')}


def validate_official(value,identity,fact):
    """Validate original CLI values, never classify log text here."""
    if not isinstance(value,dict) or set(value)!={'result','diagnostics'}:raise ValueError('official_message_schema')
    result=value['result'];diagnostics=value['diagnostics']
    keys={'schema_version','case_id','status','message','build_exit_code','duration_seconds','timed_out','target_arch','patch_applied','artifact_validation_passed','artifacts','security'}
    if not isinstance(result,dict) or set(result)!=keys:raise ValueError('official_result_schema')
    if result['schema_version']!='1.0' or result['case_id']!=identity['case_id'] or result['target_arch']!=identity['target']:raise ValueError('official_result_identity')
    if result['status'] not in ('succeeded','failed','unresolvable','timeout','invalid_patch','infrastructure_error'):raise ValueError('official_result_status')
    if type(result['message']) is not str or len(result['message'])>16384:raise ValueError('official_result_message')
    if result['build_exit_code'] is not None and (type(result['build_exit_code']) is not int or not -255<=result['build_exit_code']<=255):raise ValueError('official_exit_type')
    if type(result['duration_seconds']) is not int or result['duration_seconds']<0:raise ValueError('official_duration_type')
    for key in ('timed_out','patch_applied','artifact_validation_passed'):
        if type(result[key]) is not bool:raise ValueError('official_result_boolean')
    if result['security']!={'mode':'privileged','safe_for_untrusted_submission':False} or type(result['security']['safe_for_untrusted_submission']) is not bool:raise ValueError('official_result_security')
    artifacts=result['artifacts']
    if type(artifacts) is not list or len(artifacts)>256:raise ValueError('official_artifacts_limit')
    import re
    for item in artifacts:
        if not isinstance(item,dict) or set(item)!={'kind','path','size_bytes','sha256','rpm_query_ok'}:raise ValueError('official_artifact_schema')
        if item['kind'] not in ('binary','source') or type(item['path']) is not str or len(item['path'])>4096 or type(item['size_bytes']) is not int or item['size_bytes']<0 or type(item['rpm_query_ok']) is not bool or not isinstance(item['sha256'],str) or not re.fullmatch('[a-f0-9]{64}',item['sha256']):raise ValueError('official_artifact_type')
    if not isinstance(diagnostics,dict) or set(diagnostics)!={'schema_version','case_id','status','target_arch','execution'}:raise ValueError('official_diagnostics_schema')
    for key in ('schema_version','case_id','status','target_arch'):
        if diagnostics[key]!=result[key]:raise ValueError('official_diagnostics_identity')
    execution=diagnostics['execution']
    if not isinstance(execution,dict) or set(execution)!={'stage','launched','reached_real_build','resolver_unresolved_count'}:raise ValueError('official_execution_schema')
    if type(execution['stage']) is not str or len(execution['stage'])>128 or type(execution['launched']) is not bool or type(execution['reached_real_build']) is not bool or type(execution['resolver_unresolved_count']) is not int or execution['resolver_unresolved_count']<0:raise ValueError('official_execution_type')
    if fact and fact['result_known']:
        expected=fact['exit_code'] if fact['exit_code'] is not None else -fact['signal']
        if result['build_exit_code']!=expected:raise ValueError('official_target_conflict')
    return value


class Receiver:
    def __init__(self,identity,phase=None,phase_identity=None,*,connected=None,forward=None,hello_deadline=None):
        self.identity=identity;self.token=secrets.token_hex(32);self.temp=None;self.path=None
        self.socket=connected;self.connected=connected is not None;self.forward=forward;self.hello_deadline=hello_deadline
        if connected is None:
            self.temp=tempfile.TemporaryDirectory(prefix='evident-outcome-')
            self.path=Path(self.temp.name)/'channel';self.socket=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            self.socket.bind(str(self.path));self.socket.listen(1)
        self.socket.settimeout(.1)
        self.started=time.monotonic();self.stop=threading.Event();self.connection=None;self.fact=None;self.wait_seconds=0.;self.errors=[]
        self.cli_finished=False
        self.official_result=None;self.classification_conflict=False
        self.phase=phase;self.phase_identity=phase_identity or {};self.thread=threading.Thread(target=self.receive,daemon=True);self.thread.start()
    @classmethod
    def inherited(cls,identity,phase=None,phase_identity=None,*,activity_deadline=None):
        if activity_deadline is not None and (type(activity_deadline) not in (float,int) or not math.isfinite(activity_deadline)):
            raise ValueError('bridge_activity_deadline')
        parent,child=socket.socketpair(socket.AF_UNIX,socket.SOCK_STREAM)
        return cls(identity,phase,phase_identity,connected=parent,hello_deadline=activity_deadline),child
    def environment(self,child,base=None):
        env=PhaseEnvironment(base or {});env.outcome_socket=child
        env.update(EVIDENT_SUITE_OUTCOME_FD=str(child.fileno()),EVIDENT_SUITE_OUTCOME_TOKEN=self.token,
            EVIDENT_SUITE_OUTCOME_IDENTITY=json.dumps(self.identity))
        phase_fds(env)
        return env
    def receive(self):
        try:
            if self.connected:client=self.socket
            else:
                while not self.stop.is_set():
                    try:client,_=self.socket.accept();break
                    except socket.timeout:continue
                else:return
            self.connection=client;client.settimeout(.25)
            # An inherited peer is the owned phase child. Preparation consumes its
            # existing activity budget; phase exit/cancellation also closes this FD.
            hello=read(client,self.hello_deadline if self.connected else time.monotonic()+.5,self.stop.is_set)
            if hello!={'token':self.token,'identity':self.identity}:raise ValueError('bridge_launcher_identity')
            frame(client,{'accepted':True})
            # Socket is created before target launch and is never inherited by target.
            while not self.stop.is_set():
                try:message=read(client,cancel=self.stop.is_set)
                except socket.timeout:continue
                if message.get('identity')!=self.identity:raise ValueError('bridge_identity_changed')
                keys={'progress':{'identity','kind','target_wait_seconds'},'terminal':{'identity','kind','outcome'},'cli_finished':{'identity','kind'},'official_result':{'identity','kind','value'},'official_conflict':{'identity','kind'}}
                if set(message)!=keys.get(message.get('kind')):raise ValueError('bridge_message_schema')
                if message.get('kind')=='progress':
                    value=message.get('target_wait_seconds')
                    if type(value) not in (float,int) or not math.isfinite(value) or value<self.wait_seconds or value>time.monotonic()-self.started:raise ValueError('bridge_wait')
                    self.wait_seconds=value
                    if self.forward:self.forward.send('progress',target_wait_seconds=value)
                    if self.phase:audit(self.phase,{**self.phase_identity,'clock':'target-wait-v1','target_wait_seconds':value})
                elif message.get('kind')=='terminal':
                    if self.fact is not None:raise ValueError('duplicate_bridge_terminal')
                    fact=validate_fact(message.get('outcome'),self.identity)
                    self.fact=fact
                    if self.forward:self.forward.send('terminal',outcome=fact)
                elif message.get('kind')=='official_result':
                    if self.classification_conflict:raise ValueError('official_result_after_conflict')
                    value=validate_official(message.get('value'),self.identity,self.fact)
                    if self.official_result is not None and value!=self.official_result:
                        self.reject_official()
                        raise ValueError('official_result_conflict')
                    self.official_result=value
                    if self.forward:self.forward.send('official_result',value=value)
                elif message.get('kind')=='official_conflict':
                    self.reject_official()
                elif message.get('kind')=='cli_finished':
                    if self.cli_finished:raise ValueError('duplicate_cli_finished')
                    self.cli_finished=True
                else:raise ValueError('bridge_message_kind')
        except EOFError:pass
        except (OSError,ValueError,TypeError,KeyError) as e:
            self.errors.append(type(e).__name__+':'+str(e)[:120])
            if self.official_result is not None or self.classification_conflict:
                self.reject_official()
    def reject_official(self):
        self.classification_conflict=True;self.official_result=None
        if self.forward:self.forward.send('official_conflict')
    def close(self):
        self.thread.join(.35)
        self.stop.set()
        if self.connection:
            try:self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:pass
        self.thread.join(.6);self.socket.close()
        if self.connection:self.connection.close()
        if self.temp:self.temp.cleanup()


class Sender:
    def __init__(self,identity,*,inherited=False):
        self.identity=identity;self.sock=None;self.lock=threading.Lock()
        prefix='EVIDENT_SUITE_OUTCOME_' if inherited else 'EVIDENT_OUTCOME_'
        if not os.environ.get(prefix+('FD' if inherited else 'SOCKET')):return
        try:
            if inherited:
                fd=int(os.environ[prefix+'FD']);self.sock=socket.socket(fileno=fd)
                os.set_inheritable(fd,False)
                if self.sock.family!=socket.AF_UNIX or self.sock.type!=socket.SOCK_STREAM:raise ValueError('suite_outcome_socket_type')
                self.sock.getpeername()
                if json.loads(os.environ[prefix+'IDENTITY'])!=identity:raise ValueError('suite_outcome_identity')
            else:
                self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
                self.sock.settimeout(.1);self.sock.connect(os.environ[prefix+'SOCKET'])
            self.sock.settimeout(.1)
            frame(self.sock,{'token':os.environ[prefix+'TOKEN'],'identity':identity})
            if read(self.sock,time.monotonic()+.2)!={'accepted':True}:raise ValueError('bridge_not_accepted')
        except (OSError,ValueError,EOFError):self.close()
    def send(self,kind,**values):
        if self.sock is None:return False
        with self.lock:
            try:frame(self.sock,dict(identity=self.identity,kind=kind,**values));return True
            except (OSError,ValueError):self.close();return False
    def close(self):
        if self.sock is not None:self.sock.close();self.sock=None
