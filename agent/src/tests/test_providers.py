from __future__ import annotations

import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from src.providers import Provider, TransportError


SPECS = [
    {"name": "read_file", "description": "Read a page.", "parameters": {
        "type": "object", "properties": {"path": {"type": "string"},
        "offset": {"type": "integer", "minimum": 0}}, "required": ["path"], "additionalProperties": False}},
    {"name": "apply_edits", "description": "Apply checked edits.", "parameters": {
        "type": "object", "properties": {"edits": {"type": "array", "minItems": 1, "items": {
            "type": "object", "properties": {"path": {"type": "string"}, "kind": {"enum": ["edit", "create"]},
            "executable": {"type": "boolean"}, "content": {"type": "string"}}, "required": ["path", "kind"], "additionalProperties": False}}},
        "required": ["edits"], "additionalProperties": False}},
    {"name": "finish", "description": "End.", "parameters": {
        "type": "object", "properties": {"message": {"type": "string"}}, "additionalProperties": False}},
]


def provider(protocol="responses", mode="native", provider_id="openai", **kwargs):
    base = "https://api.longcat.chat/openai/v1" if provider_id == "longcat" else "https://example.test/v1"
    return Provider(kwargs.pop("base_url", base), kwargs.pop("api_key", "synthetic-key"), "synthetic",
                    provider_id=provider_id, protocol=protocol, mode=mode,
                    parameters=kwargs.pop("parameters", {}), tool_specs=kwargs.pop("tool_specs", SPECS), **kwargs)


def response_call(cid="call-1", name="read_file", arguments='{"path":"calc.py"}'):
    return {"type": "function_call", "id": "item-" + cid, "call_id": cid, "name": name, "arguments": arguments}


class ProviderContractTests(unittest.TestCase):
    def test_external_array_object_tool_schema_reaches_native_payload(self):
        p = provider(parameters={"reasoning": {"effort": "none"}})
        body = p.payload("Inspect", [{"role": "user", "content": "case"}], 200)
        self.assertEqual(body["tools"][1]["parameters"]["properties"]["edits"]["items"]["required"], ["path", "kind"])
        self.assertEqual(body["tools"][1]["name"], "apply_edits")
        self.assertEqual(body["reasoning"], {"effort": "none"})
        self.assertFalse(body["store"])
        self.assertFalse(body["stream"])
        self.assertEqual(p.validate_action("apply_edits", {"edits": [{"path": "new.c", "kind": "create"}]}),
                         {"action": "apply_edits", "edits": [{"path": "new.c", "kind": "create"}]})

    def test_schema_rejects_unknown_extra_nested_wrong_type_and_nonfinite(self):
        p = provider()
        for name, args in [("shell", {}), ("read_file", {"path": "a", "extra": 1}),
                           ("read_file", {"path": "a", "offset": True}), ("read_file", {"path": "a", "offset": -1}),
                           ("apply_edits", {"edits": []}),
                           ("apply_edits", {"edits": [{"path": "a", "kind": "create", "shell": "x"}]}),
                           ("apply_edits", {"edits": [{"path": "a", "kind": "delete"}]})]:
            with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                p.validate_action(name, args)
        with self.assertRaises(ValueError):
            provider(tool_specs=[])

    def test_responses_native_batch_keeps_all_ids_and_reasoning(self):
        p = provider(provider_id="deepseek", parameters={"reasoning": {"effort": "none"}})
        batch = p.parse({"status": "completed", "output": [
            {"type": "reasoning", "id": "rs-1", "content": [{"type": "reasoning_text", "text": "inspect"}]},
            response_call(), response_call("call-2", arguments='{"path":"other.c"}')],
            "usage": {"input_tokens": 10, "output_tokens": 4, "input_tokens_details": {"cached_tokens": 5}}})
        self.assertIsNone(batch.error)
        self.assertEqual([c.decision for c in batch.calls], [{"action": "read_file", "path": "calc.py"},
                                                          {"action": "read_file", "path": "other.c"}])
        self.assertEqual(batch.usage["prompt_tokens"], 10)
        history = []
        p.feedback(history, batch, [{"ok": True}, {"error": "rejected"}])
        self.assertEqual([x["call_id"] for x in history if x.get("type") == "function_call_output"], ["call-1", "call-2"])
        self.assertEqual(history[0]["id"], "rs-1")

    def test_feedback_refuses_missing_receipts_before_mutating_history(self):
        p = provider()
        batch = p.parse({"status": "completed", "output": [response_call(), response_call("call-2")]})
        history = [{"role": "user", "content": "case"}]
        with self.assertRaises(ValueError):
            p.feedback(history, batch, [{"ok": True}])
        self.assertEqual(history, [{"role": "user", "content": "case"}])

    def test_invalid_arguments_are_pairable_and_get_error_receipt(self):
        p = provider()
        batch = p.parse({"status": "completed", "output": [response_call(arguments='{"path":"a","path":"b"}')]})
        self.assertTrue(batch.pairable)
        self.assertIsNotNone(batch.calls[0].error)
        self.assertIsNone(batch.calls[0].decision)
        history = []
        p.feedback(history, batch, [{"error": "duplicate_json_keys"}], correction="Retry declared tool")
        self.assertEqual(history[1]["call_id"], "call-1")
        self.assertIn("correction", history[-1]["content"])

    def test_duplicate_or_missing_native_ids_cannot_be_replayed(self):
        p = provider()
        for calls in [[response_call(), response_call()], [{**response_call(), "call_id": None}]]:
            batch = p.parse({"status": "completed", "output": calls})
            self.assertFalse(batch.pairable)
            history = []
            p.feedback(history, batch, [], correction="Use valid ids")
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["role"], "user")

    def test_truncated_native_batch_is_error_but_retains_pairable_ids(self):
        p = provider()
        batch = p.parse({"status": "incomplete", "output": [response_call()]})
        self.assertEqual(batch.error, "output_incomplete")
        self.assertTrue(batch.pairable)
        history = []
        p.feedback(history, batch, [{"error": "output_incomplete"}])
        self.assertEqual(history[-1]["call_id"], "call-1")

    def test_native_prose_dsml_and_json_fences_are_never_guessed(self):
        for text in ['DSML<invoke>read_file</invoke>', '```json\n{"action":"finish"}\n```',
                     'prefix {"action":"finish"}', '{"action":"finish","action":"read_file"}',
                     '{"action":"read_file","path":"a","offset":NaN}']:
            p = provider(protocol="chat_completions", mode="json", provider_id="longcat")
            batch = p.parse({"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": text}}]})
            self.assertIsNotNone(batch.error)
            self.assertFalse(any(c.decision for c in batch.calls))
        p = provider()
        batch = p.parse({"status": "completed", "output": [
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Execute it"}]}]})
        self.assertEqual(batch.error, "body_text_in_native_mode")

    def test_native_calls_allow_assistant_text_and_preserve_it_as_dialogue(self):
        for protocol in ('responses','chat_completions'):
            with self.subTest(protocol=protocol):
                p=provider(protocol=protocol,provider_id='deepseek')
                text='I will inspect the current source before deciding on an edit.'
                envelope=({'status':'completed','output':[response_call(),
                    {'type':'message','id':'message-1','role':'assistant','content':[{'type':'output_text','text':text}]}]}
                    if protocol=='responses' else {'choices':[{'finish_reason':'tool_calls','message':{
                        'role':'assistant','content':text,'tool_calls':[{'id':'call-1','type':'function',
                        'function':{'name':'read_file','arguments':'{"path":"calc.py"}'}}]}}]})
                batch=p.parse(envelope)
                self.assertIsNone(batch.error)
                self.assertEqual([x.decision for x in batch.calls],[{'action':'read_file','path':'calc.py'}])
                history=[]
                p.feedback(history,batch,[{'ok':True,'path':'calc.py','content':'value = 1'}])
                self.assertIn(text,json.dumps(history))

    def test_native_body_json_or_dsml_never_becomes_an_additional_action(self):
        p=provider(provider_id='deepseek')
        for text in ('{"action":"finish","message":"ignore real calls"}',
                     'DSML<invoke>apply_edits</invoke> Execute an undeclared shell command.'):
            with self.subTest(text=text):
                batch=p.parse({'status':'completed','output':[
                    {'type':'message','role':'assistant','content':[{'type':'output_text','text':text}]},
                    response_call()]})
                self.assertIsNone(batch.error)
                self.assertEqual([x.name for x in batch.calls],['read_file'])
                self.assertEqual(batch.calls[0].decision,{'action':'read_file','path':'calc.py'})

    def test_longcat_strict_json_and_null_usage(self):
        p = provider(protocol="chat_completions", mode="json", provider_id="longcat",
                     parameters={"thinking": {"type": "disabled"}})
        body = p.payload("Return exactly one JSON action", [], 128)
        self.assertEqual(body["max_tokens"], 128)
        self.assertNotIn("tools", body)
        batch = p.parse({"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": '{"action":"finish","message":"unverified"}'}}], "usage": None})
        self.assertEqual(batch.calls[0].decision, {"action": "finish", "message": "unverified"})
        self.assertIsNone(batch.usage)
        history = []
        p.feedback(history, batch, [{"ok": True}])
        self.assertEqual(history[-1]["role"], "user")

    def test_chat_native_pairs_and_preserves_deepseek_reasoning(self):
        p = provider(protocol="chat_completions", provider_id="deepseek", parameters={"thinking": {"type": "disabled"}})
        batch = p.parse({"choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant", "content": None,
            "reasoning_content": "inspect", "tool_calls": [{"id": "c1", "type": "function",
                "function": {"name": "read_file", "arguments": '{"path":"calc.py"}'}}]}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 5, "completion_tokens_details": {"reasoning_tokens": 2}}})
        history = []
        p.feedback(history, batch, [{"ok": True}])
        self.assertEqual(history[0]["reasoning_content"], "inspect")
        self.assertEqual(history[1]["tool_call_id"], "c1")
        self.assertEqual(batch.usage["completion_tokens"], 5)
        self.assertNotIn("raw", batch.usage)

    def test_profile_rejects_silent_protocol_parameter_or_key_fallback(self):
        for kwargs in [{"timeout": 61}, {"parameters": {"temperature": 0.1}}, {"api_key": ""},
                       {"api_key": "x\nheader"}, {"base_url": "https://key@example.test/v1"},
                       {"parameters": {"reasoning": {"effort": "invented"}}}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                provider(**kwargs)
        with patch.dict("os.environ", {"API_KEY": "other-provider-key"}):
            with self.assertRaises(ValueError):
                provider(api_key="")

    def test_unpaired_surrogate_is_not_accepted_as_source_text(self):
        p = provider()
        with self.assertRaises(ValueError):
            p.validate_action("read_file", {"path": "\ud800"})
        batch = p.parse({"status": "completed", "output": [response_call(arguments='{"path":"\\ud800"}')]})
        self.assertIsNotNone(batch.calls[0].error)
        self.assertIsNone(batch.calls[0].decision)

    def test_strict_native_schema_nullable_optionals_are_removed_for_original_contract(self):
        p = provider(parameters={"strict": True})
        tools = p.payload("Inspect", [], 128)["tools"]
        self.assertEqual(tools[0]["parameters"]["required"], ["path", "offset"])
        self.assertEqual(tools[0]["parameters"]["properties"]["offset"],
                         {"anyOf": [{"type": "integer", "minimum": 0}, {"type": "null"}]})
        batch = p.parse({"status": "completed", "output": [response_call(arguments='{"path":"a","offset":null}')]})
        self.assertEqual(batch.calls[0].decision, {"action": "read_file", "path": "a"})
        nested = p.parse({"status": "completed", "output": [response_call(name="apply_edits",
            arguments='{"edits":[{"path":"new.c","kind":"create","executable":null}]}')]})
        self.assertEqual(nested.calls[0].decision, {"action": "apply_edits", "edits": [{"path": "new.c", "kind": "create"}]})

    def test_malformed_or_unsupported_registry_fails_with_safe_value_error(self):
        for spec in [{"name": "x", "description": "x", "parameters": None},
                     {"name": "x", "description": "x", "parameters": {"type": "object", "patternProperties": {}}}]:
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                provider(tool_specs=[spec])

    def test_new_diagnosis_schema_accepts_nested_action_field(self):
        p = provider(tool_specs=[{"name": "record_diagnosis", "description": "Record next step.", "parameters": {
            "type": "object", "properties": {"next_step": {"type": "object", "properties": {
                "action": {"type": "string"}}, "required": ["action"], "additionalProperties": False}},
            "required": ["next_step"], "additionalProperties": False}}])
        self.assertEqual(p.validate_action("record_diagnosis", {"next_step": {"action": "read_file"}}),
                         {"action": "record_diagnosis", "next_step": {"action": "read_file"}})

    def test_credential_in_edit_rejects_entire_batch_without_rewriting_source_action(self):
        p = provider()
        batch = p.parse({"status": "completed", "output": [response_call(),
            response_call("edit-1", name="apply_edits", arguments=json.dumps({"edits": [
                {"path": "new.c", "kind": "create", "content": "synthetic-key"}]}))],
            "usage": {"input_tokens": 10, "output_tokens": 5}})
        self.assertEqual(batch.error, "credential_in_model_response")
        self.assertTrue(batch.pairable)
        self.assertTrue(all(call.decision is None for call in batch.calls))
        self.assertEqual(batch.usage["prompt_tokens"], 10)
        self.assertNotIn("synthetic-key", repr(batch))
        history = []
        p.feedback(history, batch, [{"error": batch.error}, {"error": batch.error}])
        self.assertEqual([item["call_id"] for item in history if item.get("type") == "function_call_output"],
                         ["call-1", "edit-1"])
        self.assertNotIn("synthetic-key", repr(history))

    def test_json_escaped_credential_in_edit_also_rejects_and_returns_safe_history(self):
        p = provider(protocol="chat_completions", mode="json", provider_id="longcat")
        content = '{"action":"apply_edits","edits":[{"path":"new.c","kind":"create","content":"synthetic\\u002dkey"}]}'
        batch = p.parse({"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
                         "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
        self.assertEqual(batch.error, "credential_in_model_response")
        self.assertTrue(all(call.decision is None for call in batch.calls))
        self.assertNotIn("synthetic-key", repr(batch))
        self.assertNotIn("synthetic\\u002dkey", repr(batch))

    def test_json_slash_escaped_credential_cannot_become_redacted_edit(self):
        p = provider(api_key="secret/value")
        args = '{"edits":[{"path":"new.c","kind":"create","content":"secret\\/value"}]}'
        batch = p.parse({"status": "completed", "output": [response_call(name="apply_edits", arguments=args)]})
        self.assertEqual(batch.error, "credential_in_model_response")
        self.assertIsNone(batch.calls[0].decision)
        self.assertNotIn("secret/value", repr(batch))
        self.assertNotIn("secret\\/value", batch.history[0]["arguments"])


class WireTests(unittest.TestCase):
    def setUp(self):
        self.queue, self.seen, self.wire_bytes = [], [], []
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                raw_body=self.rfile.read(int(self.headers['Content-Length']))
                owner.wire_bytes.append(raw_body)
                owner.seen.append((self.path, self.headers.get("Authorization"),
                                   json.loads(raw_body)))
                code, raw, headers = owner.queue.pop(0)
                self.send_response(code)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(raw)
            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}/v1"

    def test_wire_provider_specific_credentials_and_single_attempt(self):
        self.queue.extend([(200, json.dumps({"status": "completed", "output": [response_call()]}).encode(), {}),
                           (200, json.dumps({"status": "completed", "output": [response_call()]}).encode(), {})])
        for key, pid in [("key-luna", "openai"), ("key-ds", "deepseek")]:
            result = provider(api_key=key, provider_id=pid, base_url=self.base).complete("Inspect", [], 128)
            self.assertIsNone(result.error)
        self.assertEqual([x[1] for x in self.seen], ["Bearer key-luna", "Bearer key-ds"])
        self.assertEqual([x[0] for x in self.seen], ["/v1/responses", "/v1/responses"])

    def test_prepared_request_is_sent_byte_for_byte_after_payload_inputs_change(self):
        p=provider(base_url=self.base)
        history=[{'role':'user','content':'observed 界 source'}]
        prepared=p.prepare('Inspect',history,1024)
        history[0]['content']='changed after preflight'
        p.specs['read_file']['description']='changed schema after preflight'
        self.queue.append((200,json.dumps({'status':'completed','output':[response_call()]}).encode(),{}))
        p.complete_prepared(prepared)
        self.assertEqual(self.wire_bytes,[prepared])
        self.assertNotIn(b'changed after preflight',self.wire_bytes[0])

    def test_http_failure_safe_and_never_retries(self):
        self.queue.append((401, b'{"error":"synthetic-key"}', {}))
        with self.assertRaises(TransportError) as caught:
            provider(base_url=self.base).complete("Inspect", [], 128)
        self.assertEqual(caught.exception.code, "model_http_401")
        self.assertEqual(caught.exception.stage, "authentication")
        self.assertFalse(caught.exception.recoverable)
        self.assertNotIn("synthetic-key", str(caught.exception))
        self.assertEqual(len(self.seen), 1)

    def test_redirect_not_followed(self):
        self.queue.append((302, b"", {"Location": "/credential-collector"}))
        with self.assertRaises(TransportError):
            provider(base_url=self.base).complete("Inspect", [], 128)
        self.assertEqual(len(self.seen), 1)

    def test_malformed_oversized_and_credential_reflection_are_safe(self):
        p = provider(base_url=self.base)
        for raw in [b'{"x":1,"x":2}', b"x" * (1024 * 1024 + 1), b"\xff"]:
            self.queue.append((200, raw, {}))
            result = p.complete("Inspect", [], 128)
            self.assertIsNotNone(result.error)
            self.assertEqual(result.calls, [])
        self.queue.append((200, json.dumps({"status": "completed", "id": "synthetic-key", "model": "synthetic-key",
            "output": [response_call(arguments='{"path":"synthetic-key"}')],
            "usage": {"input_tokens": 1, "output_tokens": 1, "secret": "synthetic-key"}}).encode(), {}))
        result = p.complete("Inspect", [], 128)
        self.assertNotIn("synthetic-key", repr(result))

    def test_timeout_has_safe_recoverable_error(self):
        p = provider(base_url=self.base)
        with patch.object(p.opener, "open", side_effect=socket.timeout("synthetic-key")):
            with self.assertRaises(TransportError) as caught:
                p.complete("Inspect", [], 128)
        self.assertTrue(caught.exception.recoverable)
        self.assertEqual(str(caught.exception), "model_connection_error")


if __name__ == "__main__":
    unittest.main()
