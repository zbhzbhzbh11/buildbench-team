"""Export the reviewed copy and case cards; no network calls or changes to input."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.analysis_and_repair.history_data import normalize_record


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checked_selection(entry, raw, source_root):
    entry = json.loads(json.dumps(entry))
    snapshot_path = source_root / raw['source_snapshot']
    snapshot = json.loads(snapshot_path.read_text(encoding='utf-8-sig'))
    texts = {snapshot['url']: snapshot['body']}
    texts.update({c['url']: c['body'] for c in snapshot['comments']})
    for review in entry.get('method_reviews', []):
        checked = []
        for evidence in review.get('feedback_evidence', []):
            if evidence['quote'] not in texts.get(evidence['url'], ''):
                raise ValueError(f"Feedback quote not in saved source: {evidence['url']}")
            checked.append({**evidence, 'kind': '本轮核对原文效果反馈',
                            'snapshot': str(snapshot_path.relative_to(source_root)),
                            'snapshot_sha256': sha(snapshot_path)})
        review['checked_feedback_evidence'] = checked
    return entry


def export(input_path, selection_path, output_path, report_dir):
    raw_rows = [json.loads(line) for line in input_path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    selection = json.loads(selection_path.read_text(encoding='utf-8-sig'))
    selections = {c['issue_number']: c for c in selection['cases']}
    if len(selections) != len(selection['cases']):
        raise ValueError('Duplicate selection issue')
    rows, exclusions = [], []
    for raw in raw_rows:
        entry = selections.get(raw['issue_number'])
        if entry:
            entry = checked_selection(entry, raw, input_path.parent)
        row = normalize_record(raw, entry)
        if row is not None:
            for method in row['methods']:
                for evidence in method['evidence']:
                    snapshot = evidence.get('snapshot')
                    if not snapshot or not snapshot.endswith(('.diff', '.patch')):
                        continue
                    patch = (input_path.parent / snapshot).resolve()
                    if not patch.is_relative_to(input_path.parent.resolve()):
                        raise ValueError('Patch snapshot escapes the evidence directory')
                    if patch.is_file():
                        row['patch_ids'].append('sha256:' + sha(patch))
            row['patch_ids'] = sorted(set(row['patch_ids']))
            rows.append(row)
        else:
            reason = '来源对应未确认' if raw['source_match']['status'] != '原始内容有对应证据' else '非构建用途'
            exclusions.append({'issue': raw['issue_number'], 'reason': reason})
    chosen = [r for r in rows if r['selected']]
    if len(chosen) != len(selections):
        raise ValueError('Selected record failed provenance/domain filter')
    output_path.parent.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)
    output_path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')
    (report_dir/'精选案例.json').write_text(json.dumps(chosen,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    overview = ['# 精选构建参考案例（12条）', '',
                '这是知识参考集，不是测试集。全部未独立复现。来源反馈不表示当前修复成功。', '',
                '按有具体方法、可靠来源、明确限制和问题覆盖筛选；包含RPM、容器、镜像和平台，不能统称12条RPM源码修复。', '',
                '| issue | 类别 | 来源效果等级 |', '| --- | --- | --- |']
    for r in chosen:
        overview.append(f"| [{r['issue_number']}]({r['source_url']}) | {r['case_kind']} | {'；'.join(m['effect_status'] for m in r['methods'])} |")
    for r in chosen:
        overview += ['', f"## {r['issue_number']}：{r['title']}", '',
                     f"来源：[原始issue]({r['source_url']})；原CSV行号：{r['source_row']}；用途：{r['domain']}。", '',
                     f"入选依据：{r['selection_reason']}", '',
                     f"报错/现象：{r['error_log'][:1500] or '没有确认的实际文本报错；参见来源的产物现象描述。'}", '']
        for i,m in enumerate(r['methods'],1):
            overview += [f"### 方法{i}", '', f"- 操作：{m['action']}", f"- 适用条件：{m['scope']}",
                         f"- 效果等级：{m['effect_status']}", f"- 来源所述结果：{m['result']}",
                         '- 当前独立验证：未复现，不能作为当前修复成功。']
            for e in m['evidence']:
                overview.append(f"- 证据：[原文]({e['url']})：{e.get('quote','')[:220].replace(chr(10),' ')}")
        overview += ['', '缺失材料：', ''] + [f'- {gap}' for gap in r['missing_materials']]
    (report_dir/'精选案例说明.md').write_text('\n'.join(overview)+'\n',encoding='utf-8')
    with (report_dir/'筛选清单.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f); w.writerow(['issue','用途','类别','是否入选','入选依据或未入选原因','方法效果','缺失材料'])
        for r in rows:
            reason=r['selection_reason'] if r['selected'] else '无具体方法' if not r['methods'] else '有方法但本轮优先选择证据更完整或覆盖不同问题的记录；未判定其无价值'
            w.writerow([r['issue_number'],r['domain'],r['case_kind'],r['selected'],reason,
                        '；'.join(m['effect_status'] for m in r['methods']),'；'.join(r['missing_materials'])])
        for r in exclusions:
            w.writerow([r['issue'],'','','False',r['reason'],'',''])
    stats={'source_rows':len(raw_rows),'exported_confirmed_build_records':len(rows),
           'selected':len(chosen),'domain_counts':dict(Counter(r['domain'] for r in rows)),
           'selected_effect_statuses':dict(Counter(m['effect_status'] for r in chosen for m in r['methods'])),
           'selected_with_historical_feedback':sum(any(m['historical_effect_confirmed'] for m in r['methods']) for r in chosen),
           'independently_reproduced':0,'input_sha256':sha(input_path),'selection_sha256':sha(selection_path),
           'output_sha256':sha(output_path), 'runtime_data_bytes':output_path.stat().st_size,
           'excluded':dict(Counter(r['reason'] for r in exclusions))}
    (report_dir/'导出验收.json').write_text(json.dumps(stats,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return stats


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path,required=True)
    p.add_argument('--selection',type=Path,default=ROOT/'knowledge_base/build_history_selection.json')
    p.add_argument('--output',type=Path,default=ROOT/'knowledge_base/build_history_enriched.jsonl')
    p.add_argument('--report-dir',type=Path,required=True)
    a=p.parse_args()
    print(json.dumps(export(a.input,a.selection,a.output,a.report_dir),ensure_ascii=False,indent=2))
