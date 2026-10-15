"""Evidence-preserving projection of the reviewed historical record copy."""
from __future__ import annotations

import hashlib
import json
import re

CONFIRMED_SOURCE = '原始内容有对应证据'
BUILD_DOMAINS = {'软件包构建', '构建平台'}
FEEDBACK_STATUSES = {'来源反馈有效', '来源反馈部分有效', '历史绕过有效'}
NO_CONFIRMED_METHOD = '尚无已确认修复办法'


def canonical_patch_id(value):
    value = str(value).strip().rstrip('/').split('#', 1)[0].split('?', 1)[0]
    return re.sub(r'\.(diff|patch)$', '', value)


def patch_ids_overlap(first, second):
    for a in first:
        for b in second:
            a, b = canonical_patch_id(a), canonical_patch_id(b)
            if a == b:
                return True
            if re.fullmatch(r'[a-f0-9]{7,40}', a) and re.fullmatch(r'[a-f0-9]{7,40}', b):
                if a.startswith(b) or b.startswith(a):
                    return True
    return False


def clean_text(value):
    if value is None:
        return ''
    value = str(value).strip()
    return '' if value.lower() in {'none', 'nan', 'null'} else value


def original_fields_fingerprint(row):
    original = {k: clean_text(row.get(k)) for k in (
        'software_package_name', 'error_stage', 'error_log_content', 'predefined_error_categories')}
    return hashlib.sha256(json.dumps(original, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def normalize_record(record: dict, selection: dict | None = None) -> dict | None:
    if record.get('source_match', {}).get('status') != CONFIRMED_SOURCE:
        return None
    domain = record.get('domain', {}).get('value')
    if domain not in BUILD_DOMAINS:
        return None
    selection = selection or {}
    fields = record.get('fields', {})
    def field(name):
        entry = fields.get(name, {})
        return clean_text(entry.get('value')) if entry.get('status') == '已找到' else ''
    methods, patch_ids = [], set()
    reviews = selection.get('method_reviews', [])
    for index, fix in enumerate(record.get('fixes', [])):
        review = reviews[index] if index < len(reviews) else {}
        evidence = [dict(e) for e in fix.get('evidence', [])
                    if e.get('url') and clean_text(e.get('quote'))]
        evidence += review.get('checked_feedback_evidence', [])
        status = review.get('effect_status') or fix.get('effect_status') or '未验证'
        action = clean_text(fix.get('action'))
        if not action:
            continue
        reference_text = '\n'.join([action] + [str(e.get('quote', '')) for e in evidence])
        patch_ids.update(re.findall(r'(?<![a-f0-9])[a-f0-9]{40}(?![a-f0-9])', reference_text))
        for url in re.findall(r'https?://[^\s<>\)\]"`]+', reference_text):
            if '/commit/' in url or '/pull/' in url or url.endswith(('.patch', '.diff')):
                patch_ids.add(canonical_patch_id(url))
        for e in evidence:
            url = e['url']
            if '.diff' in url or '.patch' in url:
                patch_ids.add(canonical_patch_id(url))
                patch_ids.add('evidence-quote-sha256:' + hashlib.sha256(clean_text(e.get('quote')).encode('utf-8')).hexdigest())
            match = re.search(r'/commit/([a-f0-9]{7,40})', url)
            if match:
                patch_ids.add(match.group(1))
        methods.append({
            'action': action, 'scope': clean_text(fix.get('scope')) or '适用范围尚未确认',
            'effect_status': status, 'result': clean_text(fix.get('result')), 'evidence': evidence,
            'historical_effect_confirmed': bool(evidence and status in FEEDBACK_STATUSES),
            'independent_reproduction': '未复现', 'current_repair_verified': False,
        })
    root = record.get('root_cause', {})
    return {
        'schema_version': 1, 'id': f"obs-issue-{record['issue_number']}-row-{record['source_row']}",
        'source_row': record['source_row'], 'issue_number': record['issue_number'],
        'original_fields_sha256': original_fields_fingerprint(record.get('original', {})),
        'source_url': record.get('source_url'), 'source_identity_confirmed': True,
        'source_identity_scope': record.get('source_match', {}).get('identity_scope') or '原始内容有对应证据；采集链状态见复核副本',
        'source_match_basis': record.get('source_match', {}).get('basis', ''),
        'source_snapshot': record.get('source_snapshot'),
        'title': clean_text(record.get('title')), 'domain': domain,
        'package_name': field('software_package_name'), 'stage': field('error_stage'),
        'error_log': field('error_log_content'), 'category': field('predefined_error_categories'),
        'log_evidence': fields.get('error_log_content', {}).get('evidence', []),
        'root_cause': clean_text(root.get('value')) if root.get('status') == '已找到' else None,
        'root_cause_evidence': root.get('evidence', []),
        'applicability': {k: v for k, v in record.get('environment', {}).items()
                          if isinstance(v, dict) and v.get('status') == '已找到'},
        'methods': methods, 'patch_ids': sorted(patch_ids),
        'selected': bool(selection), 'selection_reason': selection.get('reason', ''),
        'case_kind': selection.get('case_kind', domain),
        'missing_materials': selection.get('missing_materials', record.get('gaps', [])),
        'verification_status': '未独立复现；历史反馈不代表当前修复成功',
        'current_repair_verified': False,
        'source_record_sha256': hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest(),
    }
