"""Audit saved live smoke evidence without making network requests."""
import hashlib
import json
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
summary = json.loads((root / 'summary.json').read_text(encoding='utf-8'))
checks = []
for profile in summary['profiles']:
    label = profile['provider']
    if profile.get('reason') == 'not_configured':
        assert profile['http_attempts'] == 0 and profile['status'] == 'not_run'
        checks.append({'provider': label, 'result': 'not_configured_not_run'})
        continue
    output = root / label / 'output'
    audit = json.loads((output / 'live-requests.json').read_text(encoding='utf-8'))
    result = json.loads((output / 'agent-result.json').read_text(encoding='utf-8'))
    assert audit['http_attempts'] == result['usage']['model_calls'] == profile['http_attempts'] <= 3
    hashes, response_models, paired = {}, [], []
    for record in audit['requests']:
        request_file = output / f"model-request-{record['request']:04d}.json"
        raw = request_file.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == record['request_sha256']
        assert len(raw) == record['serialized_bytes'] <= 12000
        request = json.loads(raw)
        assert request['model'] == profile['model']
        assert request['max_output_tokens'] <= 16000 and request['stream'] is False
        assert 'Authorization' not in request and 'api_key' not in request
        assert request['reasoning'] == {'effort': 'none'}
        history = request['input']
        calls = [i['call_id'] for i in history if i.get('type') == 'function_call']
        receipts = [i['call_id'] for i in history if i.get('type') == 'function_call_output']
        assert len(calls) == len(set(calls)) and sorted(calls) == sorted(receipts)
        for item in history:
            if item.get('type') == 'function_call_output':
                feedback = json.loads(item['output'])
                assert feedback['ok'] is True
                if 'sha256' in feedback:
                    hashes[item['call_id']] = feedback['sha256']
        paired.append({'request': record['request'], 'history_call_ids': calls,
                       'history_receipt_ids': receipts, 'pairing_valid': True})
        if record.get('response'):
            envelope = json.loads((output / record['response']).read_text(encoding='utf-8'))
            response_models.append(envelope.get('model'))
            assert envelope['status'] == 'completed'
            usage = envelope.get('usage')
            if record['usage_known']:
                assert usage['input_tokens'] == record['input_tokens']
                assert usage['output_tokens'] == record['output_tokens']
    actual = (root / label / 'work/repo/probe.txt').read_bytes()
    assert hashlib.sha256(actual).hexdigest() == profile['final_file_sha256']
    if profile['status'] == 'passed':
        assert profile['http_attempts'] == 3 and actual == b'after\n'
        assert result['model_completed'] and result['net_tree_change']
        assert result['changed_paths'] == ['probe.txt']
        assert result['build_result'] == 'not_run'
        assert [r['actions'] for r in audit['requests']] == [['read_file'], ['write_file'], ['finish']]
        assert [len(p['history_call_ids']) for p in paired] == [0, 1, 2]
        assert len(result['usage']['ledger']) == 3
        assert all(row['usage_known'] for row in result['usage']['ledger'])
    checks.append({'provider': label, 'result': profile['status'],
                   'http_attempts': audit['http_attempts'], 'response_models': response_models,
                   'pairing_checks': paired, 'final_file_matches': actual == b'after\n'})
assert summary['total_http_attempts'] == sum(p['http_attempts'] for p in summary['profiles']) <= 12
assert summary['total_budget_debit_cny'] <= 5
audit_report = {'offline_evidence_audit': 'passed', 'network_requests': 0, 'checks': checks}
print(json.dumps(audit_report, ensure_ascii=False, indent=2))
