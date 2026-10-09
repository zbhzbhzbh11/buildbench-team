"""Offline audit of the saved JSON Chat loop. Makes no network calls."""
import hashlib
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
s = json.loads((root / 'summary.json').read_text(encoding='utf-8'))
output = root / 'longcat/output'
audit = json.loads((output / 'live-requests.json').read_text(encoding='utf-8'))
result = json.loads((output / 'agent-result.json').read_text(encoding='utf-8'))
assert s['http_attempts'] == audit['http_attempts'] == result['usage']['model_calls'] <= 3
assert s['budget_debit_cny'] <= s['authorization']['max_cny'] == 2.5
assert s['request_url'] == 'https://api.longcat.chat/openai/v1/chat/completions'
checks = []
for r in audit['requests']:
    raw = (output / f"model-request-{r['request']:04d}.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == r['request_sha256']
    assert len(raw) == r['serialized_bytes'] <= 12000
    b = json.loads(raw)
    assert b['model'] == 'LongCat-2.0' and b['max_tokens'] == 16000
    assert b['thinking'] == {'type': 'disabled'} and b['stream'] is False
    assert not any(k in b for k in ['tools', 'tool_choice', 'Authorization', 'api_key'])
    assert all(m['role'] in ['system', 'user', 'assistant'] for m in b['messages'])
    assistants = [json.loads(m['content']) for m in b['messages'] if m['role'] == 'assistant']
    assert [a['action'] for a in assistants] == ['read_file', 'write_file'][:len(assistants)]
    for i, m in enumerate(b['messages']):
        if m['role'] == 'assistant':
            receipt = b['messages'][i + 1]
            assert receipt['role'] == 'user' and json.loads(receipt['content'])['ok'] is True
    check = {'request': r['request'], 'prior_actions': [a['action'] for a in assistants],
             'json_history_valid': True}
    if r.get('response'):
        response = json.loads((output / r['response']).read_text(encoding='utf-8'))
        check['response_model'] = response.get('model')
        check['finish_reason'] = response['choices'][0]['finish_reason']
        if r['usage_known']:
            assert response['usage']['prompt_tokens'] == r['input_tokens']
            assert response['usage']['completion_tokens'] == r['output_tokens']
    checks.append(check)
actual = (root / 'longcat/work/repo/probe.txt').read_bytes()
assert hashlib.sha256(actual).hexdigest() == s['final_file_sha256']
if s['status'] == 'passed':
    assert actual == b'after\n' and result['model_completed'] and result['net_tree_change']
    assert result['changed_paths'] == ['probe.txt'] and result['build_result'] == 'not_run'
    assert [r['actions'] for r in audit['requests']] == [['read_file'], ['write_file'], ['finish']]
    assert [len(c['prior_actions']) for c in checks] == [0, 1, 2]
    assert len(result['usage']['ledger']) == 3
report = {'offline_evidence_audit': 'passed', 'network_requests': 0, 'loop_status': s['status'],
          'checks': checks, 'final_file_matches': actual == b'after\n'}
print(json.dumps(report, ensure_ascii=False, indent=2))
