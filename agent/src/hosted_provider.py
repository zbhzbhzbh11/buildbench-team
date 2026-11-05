"""Organizer-injected model access; never falls back to a personal credential.

Request contract adapted from team EvidenT hosted_chat.py, MIT. Native actions
continue through this Agent's existing source receipts, schemas and controller.
"""
from pathlib import Path
import urllib.request
from .providers import Provider, TransportError, ModelResponse, NoRedirect
from .common import AgentError
from .capabilities import HOSTED_TRANSPORT_TIMEOUT

CONFIG_KEYS=('BB_MODEL_BASE_URL','BB_MODEL_NAME','BB_MODEL_TOKEN_FILE')
# Official SDK example: allow delivery of the server's terminal response after
# its 600-second inference limit. This does not extend the Agent's deadline.


def configuration(env):
    if any(not isinstance(env.get(k),str) or not env[k].strip() for k in CONFIG_KEYS):
        raise AgentError('hosted_configuration_incomplete')
    token=Path(env['BB_MODEL_TOKEN_FILE'])
    try:
        if not token.is_file() or token.stat().st_size>65536:raise OSError()
        key=token.read_text(encoding='utf-8').strip()
    except (OSError,UnicodeError):raise AgentError('hosted_credential_unavailable') from None
    if not key or any(c.isspace() for c in key):raise AgentError('hosted_credential_unavailable')
    return env['BB_MODEL_BASE_URL'],env['BB_MODEL_NAME'],key


class HostedProvider(Provider):
    stop_on_error=True
    max_format_corrections=2

    @staticmethod
    def recoverable_response(batch):
        """Only confirmed, complete format errors; no prose is ever executed."""
        return (batch.pairable and batch.usage is not None and (
            batch.error=='too_many_tool_calls' and batch.status=='tool_calls' or
            batch.error=='hosted_tool_finish_mismatch' and batch.status=='stop' and bool(batch.calls) or
            batch.error in {'body_text_in_native_mode','body_dsml','no_action'} and
            batch.status=='stop' and not batch.calls))

    def __init__(self,env,*,tool_specs,deadline=None,timeout=HOSTED_TRANSPORT_TIMEOUT):
        base,model,key=configuration(env)
        super().__init__(base,key,model,provider_id='organizer',protocol='chat_completions',
                         mode='native',parameters={},timeout=timeout,tool_specs=tool_specs)
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
        self.deadline=deadline;self.seen_ids=set()

    def payload(self,prompt,history,max_output,*,allowed_tools=None):
        payload=super().payload(prompt,history,max_output,allowed_tools=allowed_tools)
        pending=set();seen=set()
        for message in payload['messages']:
            role=message.get('role')
            if role=='tool':
                ident=message.get('tool_call_id')
                if ident not in pending:raise ValueError('hosted_unpaired_tool_result')
                pending.remove(ident)
            else:
                if pending:raise ValueError('hosted_missing_tool_result')
                if role=='assistant':
                    for call in message.get('tool_calls') or []:
                        ident=call.get('id')
                        if not isinstance(ident,str) or not ident or ident in seen:raise ValueError('hosted_duplicate_call_id')
                        pending.add(ident);seen.add(ident)
        if pending:raise ValueError('hosted_missing_tool_result')
        self.seen_ids.update(seen)
        return payload

    def parse(self,envelope):
        batch=super().parse(envelope)
        choices=envelope.get('choices') if isinstance(envelope,dict) else None
        message=choices[0].get('message',{}) if isinstance(choices,list) and len(choices)==1 and isinstance(choices[0],dict) else {}
        if not isinstance(message,dict):message={}
        # Confirmed, pairable calls with invalid arguments need a tool refusal
        # and correction, not a fatal transport/envelope classification.
        if message.get('role')!='assistant' or batch.usage is None:
            batch.error='hosted_response_or_usage_unconfirmed'
        if not batch.error and isinstance(choices,list) and choices and isinstance(choices[0],dict):
            if bool(message.get('tool_calls'))!=(choices[0].get('finish_reason')=='tool_calls'):
                batch.error='hosted_tool_finish_mismatch'
        if any(c.id in self.seen_ids for c in batch.calls):batch.error='hosted_duplicate_call_id'
        if not batch.error or self.recoverable_response(batch):
            self.seen_ids.update(c.id for c in batch.calls)
            batch.history=[self._redact(message)]
        return batch

    def complete_prepared(self,body):
        try:
            if self.deadline:
                with self.deadline.guard(min(self.timeout,HOSTED_TRANSPORT_TIMEOUT)):return super().complete_prepared(body)
            return super().complete_prepared(body)
        except TransportError as exc:
            exc.recoverable=False
            raise
