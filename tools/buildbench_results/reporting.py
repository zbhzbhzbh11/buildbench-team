"""Human-readable Chinese progress and lossless machine-readable exports."""
import csv
import io
import json
import pathlib

from .identity import canonical
from .snapshot import atomic_write


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)+'\n').encode('utf-8')


def counts_text(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True)


def _cell(value):
    value = '' if value is None else str(value)
    return value.replace('|', '\\|').replace('\n', ' ').replace('\r', ' ')


def csv_bytes(rows, fields):
    output = io.StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=fields, extrasaction='ignore', lineterminator='\n')
    writer.writeheader()
    for row in rows:
        cells = {}
        for key in fields:
            value = row.get(key)
            if isinstance(value, (dict, list)):
                value = canonical(value).decode('utf-8')
            if isinstance(value, str) and value.startswith(('=', '+', '-', '@')):
                value = "'"+value
            cells[key] = value
        writer.writerow(cells)
    return ('\ufeff'+output.getvalue()).encode('utf-8')


def percent(n, total):
    return f'{100*n/total:.2f}%' if total else '未知'


def write_summary(summary, output):
    output = pathlib.Path(output)
    c = summary['counts']
    lines = [f"# {summary['experiment_id']}：{summary['report_status']}", '',
             f"**本地估计 L/N＝{c['L']}/{c['N']}（{percent(c['L'],c['N'])}）；官网确认 S/N＝{c['S']}/{c['N']}（{percent(c['S'],c['N'])}）。**",
             f"已结束未通过 F＝{c['F']}；环境/材料/基础设施阻塞 B＝{c['B']}；未运行/运行中/证据待定 Q＝{c['Q']}。合计 {c['L']+c['F']+c['B']+c['Q']}＝N。", '',
             f"统计截止时间：**{summary['statistics_cutoff']}**。", '',
             f"环境覆盖 E/N＝{c['E']}/{c['N']}；可信评估完成 T/N＝{c['T']}/{c['N']}；未修改构建通过 {c['unmodified_passed']} 例。",
             '环境覆盖仅指已核验可用路线；材料齐全不会自动增加 E。T 不是成功率分母。', '',
             ('**模拟数据：仅验证统计工具，不能作为真实200例或任何真实成绩。**' if summary['simulation'] else '真实历史证据只读重算；开发验证与正式隐藏评测成绩分别记录。'), '',
             '官网状态分布：'+json.dumps(summary['official_counts'], ensure_ascii=False, sort_keys=True), '',
             '有阻塞、未决或官网待返回项时，本报告表示当前进度。原始本地观察与官网结果分别保留。', '',
             '| 精确Case ID | 本地类别 | 本地选定轮次 | 官网选定轮次 | 官网标准化状态 | 官网原始validator状态 | 回执原字段 | 完整公开日志 | 原因 |',
             '| --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    flat = []
    rounds = []
    official = []
    for row in summary['cases']:
        lines.append('| '+' | '.join(_cell(x) for x in [row['case_id'],row['local_category'],row['selected_round'],row.get('official_selected_round'),row['official_status'],row['official_raw_status'],row.get('official_receipt_raw_status'),row.get('official_full_log_obtained'),'；'.join(row['reasons'])])+' |')
        flat.append({**row, 'selected_candidate_sha256': (row['selected_candidate'] or {}).get('tree_sha256'),
                     'selected_dsc_sha256': (row['selected_candidate'] or {}).get('dsc_sha256')})
        for r in row['rounds']:
            rounds.append({'case_id':row['case_id'], **r})
        for r in row['official_history']:
            official.append({'case_id':row['case_id'], **r})
    lines += ['', '## 冻结身份', '', f"实验身份 SHA256：`{summary['identity_sha256']}`。",
              f"Case集合 SHA256：`{summary['case_set_sha256']}`。", '', '```json',
              json.dumps(summary['frozen_identity'], ensure_ascii=False, indent=2, sort_keys=True), '```', '',
              '## 证据与问题', '',
              f"问题 {len(summary['issues'])} 项。详见 [问题清单](issues.md)、[拒绝归属记录](unattributed-records.json)、[证据索引](evidence-index.json)。",
              '所有轮次见 rounds.json；官网新旧回执及来源见 official-history.json。成功证据保留具体路径、SHA256和检查项。', '']
    for row in summary['cases']:
        if row['local_category'] == 'L' or row['official_status'] == 'succeeded':
            lines += [f"### {row['case_id']}", '']
            if row['local_category'] == 'L':
                selected = next(r for r in row['rounds'] if r['round'] == row['selected_round'])
                for key, check in sorted(selected.get('checks', {}).items()):
                    lines.append(f"- {key}：{check.get('status')}；"+'；'.join(f"`{e.get('path')}` SHA256 `{e.get('sha256')}`" for e in check.get('evidence', [])))
            if row['official_status'] == 'succeeded':
                r = row['official_latest']
                lines.append(f"- 官网任务 `{r['task_id']}`，回执 `{r['receipt_id']}`，原始状态 `succeeded`。")
                lines.extend(f"- `{e['path']}` SHA256 `{e['sha256']}`" for e in r['evidence'])
            lines.append('')
    issue_lines = ['# 缺证、冲突和无法归属记录', '', f"截止时间：{summary['statistics_cutoff']}。共 {len(summary['issues'])} 项。", '']
    for item in summary['issues']:
        issue_lines += ['- `'+_cell(item['code'])+'`：'+_cell(json.dumps(item, ensure_ascii=False, sort_keys=True))]
    files = {'summary.json': json_bytes(summary), 'report.md': ('\n'.join(lines)+'\n').encode('utf-8'),
             'cases.csv': csv_bytes(flat, ['case_id','source_sha256','original_tree_sha256','target_arch','local_category','reasons','selected_round','selected_candidate_sha256','selected_dsc_sha256','official_status','official_raw_status','official_receipt_raw_status','official_selected_round','official_selected_candidate_sha256','official_full_log_obtained','environment_usable','environment_route','unmodified_passed','checks']),
             'summary.csv': csv_bytes([{**c,'experiment_id':summary['experiment_id'],'statistics_cutoff':summary['statistics_cutoff'],'simulation':summary['simulation']}], ['experiment_id','statistics_cutoff','simulation','N','L','F','B','Q','E','T','S','unmodified_passed']),
             'rounds.json': json_bytes(rounds), 'official-history.json': json_bytes(official),
             'official-history.csv': csv_bytes(official, ['case_id','receipt_id','task_id','revision','supersedes','raw_status','candidate_sha256','dsc_sha256','observed_at','source_url','evidence']),
             'issues.json': json_bytes(summary['issues']), 'issues.md': ('\n'.join(issue_lines)+'\n').encode('utf-8'),
             'unattributed-records.json': json_bytes(summary['rejected_records']),
             'evidence-index.json': json_bytes(summary.get('evidence_index', {}))}
    for name, raw in files.items():
        atomic_write(output/name, raw, immutable=True)
    return output
