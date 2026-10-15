import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools.analysis_and_repair.historical_case import HistoricalCaseRetriever, historical_case_retriever


def record(issue=1, status='原始内容有对应证据', fixes=None):
    return {
        'source_row': issue + 1, 'issue_number': issue,
        'source_match': {'status': status}, 'source_url': f'https://example.org/issues/{issue}',
        'title': 'Package missing dependency', 'domain': {'value': '软件包构建'},
        'fields': {k: {'value': v, 'status': '已找到'} for k, v in {
            'software_package_name': 'example-pkg', 'error_stage': '准备环境',
            'error_log_content': 'unresolvable nothing provides libexample >= 2',
            'predefined_error_categories': '依赖缺失'}.items()},
        'root_cause': {'value': None, 'status': '未知'}, 'environment': {},
        'fixes': fixes or [], 'gaps': ['缺少独立复现'],
    }


def method(status='建议未验证'):
    return {'action': '增加 libexample-devel 构建依赖', 'scope': '仅旧版 example-pkg',
            'result': '来源的有限反馈', 'effect_status': status,
            'evidence': [{'url': 'https://example.org/issues/1#comment-1', 'quote': 'a concrete action'}]}


class HistoryDataTests(unittest.TestCase):
    def test_embedded_commit_reference_is_indexed(self):
        from tools.analysis_and_repair.history_data import normalize_record
        m=method()
        m['action']='采用提交 fc54f7ae0cbbc3e0f36e49a73e9c52394ed44159'
        result=normalize_record(record(fixes=[m]))
        self.assertIn('fc54f7ae0cbbc3e0f36e49a73e9c52394ed44159',result['patch_ids'])

    def test_actual_export_commit_and_legacy_source_regressions(self):
        data=Path(__file__).resolve().parents[1]/'knowledge_base/build_history_enriched.jsonl'
        r=HistoricalCaseRetriever();r.load_from_jsonl(data);r.build_index()
        row=next(c for c in r.cases if c['id']=='obs-issue-9606-row-956')
        found=r.search(row['log_description'],top_k=208,exclude_patch_ids=['fc54f7ae0cbbc3e0f36e49a73e9c52394ed44159'])
        self.assertNotIn(row['id'],[x['id'] for x in found])
        legacy=HistoricalCaseRetriever();legacy.load_from_csv(data.parent/'history_soluction.csv')
        legacy.attach_legacy_provenance(data);legacy.build_index()
        hits=legacy.search('fail2ban tmpfiles.d _libexecdir fail2ban.conf',exclude_source_urls=['https://github.com/openSUSE/open-build-service/issues/10186'])
        self.assertNotIn('fail2ban_build_20',[x['id'] for x in hits])
    def test_unconfirmed_identity_is_not_exported(self):
        from tools.analysis_and_repair.history_data import normalize_record
        self.assertIsNone(normalize_record(record(status='候选对应待复核')))

    def test_category_does_not_become_root_cause(self):
        from tools.analysis_and_repair.history_data import normalize_record
        result = normalize_record(record())
        self.assertIsNone(result['root_cause'])
        self.assertEqual(result['category'], '依赖缺失')

    def test_merge_and_advice_do_not_become_confirmed_methods(self):
        from tools.analysis_and_repair.history_data import normalize_record
        for status in ['建议未验证', '已合并未验证', '维护者称修复', '来源反馈无效']:
            data = normalize_record(record(fixes=[method(status)]))
            self.assertFalse(data['methods'][0]['historical_effect_confirmed'])
            self.assertFalse(data['methods'][0]['current_repair_verified'])

    def test_positive_feedback_needs_method_evidence(self):
        from tools.analysis_and_repair.history_data import normalize_record
        m = method('来源反馈有效')
        m['evidence'] = []
        self.assertFalse(normalize_record(record(fixes=[m]))['methods'][0]['historical_effect_confirmed'])


class HistoricalCaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'history.jsonl'

    def load(self, records):
        from tools.analysis_and_repair.history_data import normalize_record
        self.path.write_text('\n'.join(json.dumps(normalize_record(r), ensure_ascii=False) for r in records), encoding='utf-8')
        retriever = HistoricalCaseRetriever()
        retriever.load_from_jsonl(self.path)
        retriever.build_index()
        return retriever

    def test_unknown_method_is_explicit(self):
        results = self.load([record()]).search('nothing provides libexample')
        self.assertEqual(results[0]['solution'], '尚无已确认修复办法')
        self.assertEqual(results[0]['methods'], [])

    def test_unverified_advice_separate_from_solution(self):
        result = self.load([record(fixes=[method()])]).search('libexample')[0]
        self.assertEqual(result['solution'], '尚无已确认修复办法')
        self.assertEqual(len(result['candidate_methods']), 1)
        self.assertEqual(result['candidate_methods'][0]['effect_status'], '建议未验证')

    def test_method_scope_source_and_limit_survive(self):
        result = self.load([record(fixes=[method('来源反馈有效')])]).search('libexample')[0]
        self.assertIn('增加 libexample-devel', result['solution'])
        self.assertEqual(result['methods'][0]['scope'], '仅旧版 example-pkg')
        self.assertTrue(result['methods'][0]['evidence'][0]['url'])
        self.assertFalse(result['current_repair_verified'])
        self.assertEqual(result['verification_status'], '未独立复现；历史反馈不代表当前修复成功')

    def test_unrelated_query_does_not_force_zero_score_case(self):
        self.assertEqual(self.load([record()]).search('zzzzzzunrelated'), [])

    def test_empty_knowledge_and_blank_query_are_safe(self):
        retriever = HistoricalCaseRetriever()
        retriever.build_index()
        self.assertEqual(retriever.search('error'), [])
        self.assertEqual(self.load([record()]).search(''), [])

    def test_exclusions_block_same_package_source_and_patch(self):
        retriever = self.load([record(fixes=[method('来源反馈有效')])])
        self.assertEqual(retriever.search('libexample', exclude_packages=['example-pkg']), [])
        self.assertEqual(retriever.search('libexample', exclude_source_urls=['https://example.org/issues/1']), [])
        retriever.cases[0]['patch_ids'] = ['abc123']
        self.assertEqual(retriever.search('libexample', exclude_patch_ids=['abc123']), [])

    def test_short_commit_and_patch_url_alias_are_excluded(self):
        retriever=self.load([record(fixes=[method()])])
        retriever.cases[0]['patch_ids']=['405750618935948f6e316c2f660ae48681e14654','https://example.org/pull/12.diff']
        self.assertEqual(retriever.search('libexample',exclude_patch_ids=['4057506']),[])
        self.assertEqual(retriever.search('libexample',exclude_patch_ids=['https://example.org/pull/12']),[])

    def test_timestamp_and_generic_error_words_do_not_create_match(self):
        r=record()
        r['title']='LUKS cryptsetup'
        r['fields']['error_log_content']['value']='[ E 172s] error unknown target type dm-crypt'
        retriever=self.load([r])
        self.assertEqual(retriever.search("[ 172s] E ModuleNotFoundError: No module named 'importlib_metadata'"),[])

    def test_legacy_without_mapping_fails_closed_on_source_or_patch_exclusion(self):
        p=Path(self.temp.name)/'legacy.csv'
        p.write_text('software_package_name,error_stage,error_log_content,predefined_error_categories\ndemo,build,compiler error,type error\n',encoding='utf-8')
        r=HistoricalCaseRetriever();r.load_from_csv(p);r.build_index()
        self.assertEqual(r.search('compiler error',exclude_source_urls=['https://example.org/issues/1']),[])
        self.assertEqual(r.search('compiler error',exclude_patch_ids=['4057506']),[])

    def test_legacy_provenance_requires_original_fields_not_only_row_number(self):
        from tools.analysis_and_repair.history_data import normalize_record
        raw=record(); raw['original']={k:v['value'] for k,v in raw['fields'].items()}
        self.path.write_text(json.dumps(normalize_record(raw)),encoding='utf-8')
        p=Path(self.temp.name)/'legacy.csv'
        p.write_text('software_package_name,error_stage,error_log_content,predefined_error_categories\nexample-pkg,准备环境,unresolvable nothing provides libexample >= 2,依赖缺失\n',encoding='utf-8')
        r=HistoricalCaseRetriever();r.load_from_csv(p);r.attach_legacy_provenance(self.path);r.build_index()
        self.assertTrue(r.cases[0]['metadata']['source_identity_confirmed'])
        self.assertEqual(r.search('libexample',exclude_source_urls=['https://example.org/issues/1']),[])
        p.write_text(p.read_text(encoding='utf-8').replace('libexample >= 2','libother >= 3'),encoding='utf-8')
        r=HistoricalCaseRetriever();r.load_from_csv(p);r.attach_legacy_provenance(self.path)
        self.assertFalse(r.cases[0]['metadata']['source_identity_confirmed'])

    def test_curated_mode_only_loads_selected_records(self):
        from tools.analysis_and_repair.history_data import normalize_record
        a,b=normalize_record(record()),normalize_record(record(2))
        a['selected'] = True
        self.path.write_text('\n'.join(json.dumps(x) for x in [a,b]), encoding='utf-8')
        r=HistoricalCaseRetriever()
        r.load_from_jsonl(self.path, selected_only=True)
        self.assertEqual(len(r.cases),1)

    def test_legacy_csv_is_explicitly_unknown(self):
        p=Path(self.temp.name)/'legacy.csv'
        p.write_text('software_package_name,error_stage,error_log_content,predefined_error_categories\ndemo,build,compiler error,type error\n', encoding='utf-8')
        r=HistoricalCaseRetriever(); r.load_from_csv(p); r.build_index()
        result=r.search('compiler error')[0]
        self.assertEqual(result['solution'], '尚无已确认修复办法')

    def test_off_mode_does_not_load_files(self):
        with patch.dict(os.environ, {'EVIDENT_HISTORY_MODE': 'off'}):
            self.assertEqual(historical_case_retriever('error'), [])

    def test_same_index_can_hide_methods_for_control_group(self):
        r=self.load([record(fixes=[method('来源反馈有效')])])
        result=r.search('libexample', include_methods=False)[0]
        self.assertEqual(result['solution'], '尚无已确认修复办法')
        self.assertEqual(result['methods'], [])
        self.assertEqual(result['candidate_methods'], [])
        self.assertEqual(result['missing_materials'], [])
        self.assertEqual(result['root_cause_evidence'], [])

    def test_precomputed_case_answer_can_be_disabled_in_experiment(self):
        import server
        with patch.dict(os.environ, {'EVIDENT_DISABLE_CASE_ANALYSIS':'1'}):
            result=json.loads(server.get_failure_solution('/unused'))
        self.assertFalse(result['available'])
        self.assertEqual(result['reason_code'], 'disabled_for_controlled_evaluation')

    def test_malformed_or_unconfirmed_runtime_row_fails_closed(self):
        self.path.write_text(json.dumps({'schema_version': 1,'source_identity_confirmed': False}),encoding='utf-8')
        with self.assertRaises(ValueError):
            HistoricalCaseRetriever().load_from_jsonl(self.path)

    def test_tool_payload_reaches_next_model_request_without_losing_methods(self):
        from client import AutoRepairClient
        payload=self.load([record(fixes=[method('来源反馈有效')])]).search('libexample')
        client=AutoRepairClient.__new__(AutoRepairClient)
        client.validator_backend='docker'; client.latest_build_result=None; client.latest_model_error=None
        client.max_tool_rounds=2; client._log=lambda *args: None
        tc=SimpleNamespace(id='history-1',function=SimpleNamespace(name='history_case_tool',arguments='{"query_log":"libexample"}'),model_dump=lambda: {})
        first=SimpleNamespace(choices=[SimpleNamespace(finish_reason='tool_calls',message=SimpleNamespace(content=None,tool_calls=[tc]))])
        last=SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop',message=SimpleNamespace(content='No current validation claimed.'))])
        received=[]
        def request(messages,tools):
            received.append(json.loads(json.dumps(messages,ensure_ascii=False)))
            return first if len(received)==1 else last
        client._request_completion=request
        async def call_tool(name,args):
            body={'allowed':True} if name=='check_repeat_tool_call' else {'hit':False} if name=='check_tool_cache' else payload if name=='history_case_tool' else {'status':'failed','build_executed':False}
            return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(body,ensure_ascii=False))])
        client.session=SimpleNamespace(call_tool=call_tool)
        asyncio.run(client._llm_tools_loop('other-package','/copy',[],[]))
        content=next(x['content'] for x in received[1] if x.get('tool_call_id')=='history-1')
        actual=json.loads(content)[0]
        self.assertEqual(actual['methods'][0]['action'],payload[0]['methods'][0]['action'])
        self.assertEqual(actual['methods'][0]['evidence'],payload[0]['methods'][0]['evidence'])
        self.assertFalse(actual['current_repair_verified'])


if __name__=='__main__': unittest.main()
