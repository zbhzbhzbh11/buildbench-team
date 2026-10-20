"""Read-only reviewed build history; diagnostic retrieval never proves a repair."""
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import re

from .knowledge import terms, excerpt

FEEDBACK_STATUSES = {'来源反馈有效', '来源反馈部分有效', '历史绕过有效'}
BUILD_DOMAINS = {'软件包构建', '构建平台'}
LOG_STOP = set('package stage log logs nothing provides needed named module modules installed '
               'requested anyway exit status unknown null none nan info debug found'.split())
REMEDY = re.compile(r'(?im)\bto fix (?:it|this|the (?:issue|problem|error))\b|'
                    r'^\s*(?:#{1,6}\s*)?(?:possible solution|solution|workaround|prefer)\s*[:：]|'
                    r'^\s*(?:修复方法|解决方法|解决方案|建议修改)\s*[:：]')


def diagnostic(value):
    value = str(value or '').strip()
    match = REMEDY.search(value)
    return value[:match.start()].rstrip() if match else value


def canonical(value):
    value = value.strip().split('#', 1)[0].split('?', 1)[0].rstrip('/')
    match = re.fullmatch(r'(sha256:)?([a-f0-9]{64})', value, re.I)
    if match:
        return 'sha256:' + match[2].lower()
    match = re.fullmatch(r'evidence-quote-sha256:([a-f0-9]{64})', value, re.I)
    if match:
        return 'evidence-quote-sha256:' + match[1].lower()
    return re.sub(r'\.(diff|patch)$', '', value)


def patch_overlap(first, second):
    for left in first:
        for right in second:
            a, b = canonical(left), canonical(right)
            if a == b:
                return True
            if re.fullmatch('[a-f0-9]{7,40}', a) and re.fullmatch('[a-f0-9]{7,40}', b) and (a.startswith(b) or b.startswith(a)):
                return True
    return False


class BuildHistory:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else Path(__file__).with_name('history_data')
        self.cache = None

    def _load(self):
        manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8-sig'))
        if (not isinstance(manifest, dict) or manifest.get('schema_version') != 1
                or not isinstance(manifest.get('corpus_version'), str)
                or type(manifest.get('records')) is not int or manifest['records'] < 1
                or not isinstance(manifest.get('sha256'), str) or not re.fullmatch('[0-9a-f]{64}', manifest['sha256'])
                or manifest.get('file') != 'build_history_enriched.jsonl'):
            raise ValueError('invalid_history_manifest')
        path = self.root / manifest['file']
        if path.is_symlink() or not path.resolve().is_relative_to(self.root.resolve()):
            raise ValueError('invalid_history_path')
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != manifest['sha256']:
            raise ValueError('history_hash_mismatch')
        if self.cache is None or self.cache[0] != digest:
            records = [json.loads(line) for line in raw.decode('utf-8-sig').splitlines() if line.strip()]
            seen = set()
            for row in records:
                if (not isinstance(row, dict) or row.get('schema_version') != 1
                        or row.get('source_identity_confirmed') is not True or row.get('domain') not in BUILD_DOMAINS
                        or not isinstance(row.get('id'), str) or not row['id'] or row['id'] in seen
                        or not isinstance(row.get('source_url'), str) or not row['source_url'].startswith(('https://', 'http://'))
                        or not isinstance(row.get('methods'), list) or any(not isinstance(m, dict) for m in row['methods'])
                        or not isinstance(row.get('patch_ids', []), list)
                        or any(not isinstance(p, str) for p in row.get('patch_ids', []))
                        or not isinstance(row.get('package_name', ''), str)):
                    raise ValueError('unreviewed_or_invalid_history_record')
                seen.add(row['id'])
            if len(records) != manifest['records']:
                raise ValueError('history_record_count_mismatch')
            indexed = []
            for row in records:
                text = '\n'.join(diagnostic(row.get(k)) for k in ('title', 'package_name', 'stage', 'error_log'))
                indexed.append((row, terms(text) - LOG_STOP))
            frequencies = Counter(t for _, tokens in indexed for t in tokens)
            weights = {t: math.log((len(records) + 1) / (df + 1)) + 1 for t, df in frequencies.items()}
            norms = {r['id']: math.sqrt(sum(weights[t] ** 2 for t in tokens)) for r, tokens in indexed}
            self.cache = (digest, indexed, weights, norms)
        if len(self.cache[1]) != manifest['records']:
            raise ValueError('history_record_count_mismatch')
        return manifest, self.cache[1:]

    @staticmethod
    def _exclusions(packages, source_urls, patch_ids):
        result = {'packages': list(packages), 'source_urls': list(source_urls), 'patch_ids': list(patch_ids)}
        path = os.getenv('EVIDENT_HISTORY_EXCLUSIONS_PATH')
        if path:
            data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
            if not isinstance(data, dict):
                raise ValueError('invalid_history_exclusions')
            for key in result:
                values = data.get(key, [])
                if not isinstance(values, list) or any(not isinstance(v, str) or not v.strip() for v in values):
                    raise ValueError('invalid_history_exclusions')
                result[key].extend(values)
        return {k: sorted(set(v)) for k, v in result.items()}

    @staticmethod
    def _view(row, query, show_methods, bounded=True):
        truncated = []
        def clip(value, size, field):
            value = str(value or '')
            if bounded and len(value) > size:
                truncated.append(field)
                return value[:size]
            return value
        def take(values, size, field):
            if bounded and len(values) > size:
                truncated.append(field)
                return values[:size]
            return values
        methods, candidates = [], []
        if show_methods:
            for index, method in enumerate(row['methods']):
                prefix = 'methods[%d]' % index
                evidence = [e for e in method.get('evidence', []) if isinstance(e, dict)
                            and isinstance(e.get('url'), str) and e['url'].startswith(('http://', 'https://'))
                            and isinstance(e.get('quote'), str) and e['quote'].strip()]
                confirmed = (method.get('historical_effect_confirmed') is True
                             and method.get('effect_status') in FEEDBACK_STATUSES and bool(evidence))
                evidence.sort(key=lambda e: ('反馈' not in str(e.get('kind', '')),
                    not bool(re.search(r'succeed|worked|resolved|成功|有效|解决', e['quote'], re.I))))
                value = {'action': clip(method.get('action'), 500, prefix + '.action'),
                         'scope': clip(method.get('scope'), 350, prefix + '.scope'),
                         'effect_status': clip(method.get('effect_status', '未验证'), 100, prefix + '.effect_status'),
                         'result': clip(method.get('result'), 250, prefix + '.result'), 'historical_effect_confirmed': confirmed,
                         'current_repair_verified': False, 'independent_reproduction': '未复现',
                         'evidence': [{'url': e['url'], 'kind': clip(e.get('kind'), 80, prefix + '.evidence.kind'),
                                       'quote': clip(e['quote'], 350, prefix + '.evidence.quote')}
                                      for e in take(evidence, 2, prefix + '.evidence')], 'evidence_count': len(evidence)}
                (methods if confirmed else candidates).append(value)
        log = diagnostic(row.get('error_log'))
        applicability = row.get('applicability') or {}
        if bounded and isinstance(applicability, dict):
            projected = {}
            for k, v in take(list(applicability.items()), 4, 'applicability'):
                key = clip(k, 80, 'applicability.key')
                if isinstance(v, dict):
                    if set(v) - {'value', 'status', 'note'}:
                        truncated.append('applicability.' + key)
                    projected[key] = {name: clip(v.get(name), size, 'applicability.' + key + '.' + name)
                                      for name, size in (('value', 250), ('status', 60), ('note', 150))}
                else:
                    projected[key] = clip(v, 350, 'applicability.' + key)
            applicability = projected
        elif not isinstance(applicability, dict):
            applicability = {'note': clip(applicability, 500, 'applicability')}
        view = {'id': row['id'], 'package_name': row.get('package_name', ''),
                'title': clip(diagnostic(row.get('title')), 350, 'title'), 'stage': clip(row.get('stage'), 120, 'stage'),
                'domain': row['domain'], 'category': clip(row.get('category'), 150, 'category'),
                'source_url': row['source_url'], 'source_identity_confirmed': True,
                'source_identity_scope': clip(row.get('source_identity_scope'), 350, 'source_identity_scope'),
                'source_record_sha256': row.get('source_record_sha256'), 'selected': row.get('selected') is True,
                'log_excerpt': excerpt(log, query, size=1000) if bounded else log, 'log_truncated': bounded and len(log) > 1000,
                'log_evidence': [{'url': e.get('url'), 'quote': clip(diagnostic(e.get('quote')), 350, 'log_evidence.quote')}
                                 for e in take(row.get('log_evidence', []), 2, 'log_evidence') if isinstance(e, dict)],
                'root_cause': clip(row.get('root_cause'), 450, 'root_cause') if show_methods else None,
                'applicability': applicability,
                'methods': take(methods, 1, 'methods'), 'candidate_methods': take(candidates, 1, 'candidate_methods'),
                'method_counts': {'confirmed': len(methods), 'candidate': len(candidates)},
                'methods_hidden': not show_methods,
                'missing_materials': [clip(m, 250, 'missing_materials.item')
                                      for m in take(row.get('missing_materials', []), 3, 'missing_materials')] if show_methods else [],
                'current_repair_verified': False,
                'verification_status': '未独立复现；历史反馈不代表当前修复成功'}
        if view['log_truncated']:
            truncated.append('error_log')
        return {**view, 'truncated': bool(truncated), 'truncated_fields': sorted(set(truncated))}

    @staticmethod
    def _blocked(row, exclusions):
        return (row.get('package_name', '').casefold().strip() in {p.casefold().strip() for p in exclusions['packages']}
                or canonical(row['source_url']) in {canonical(u) for u in exclusions['source_urls']}
                or patch_overlap(row.get('patch_ids', []), exclusions['patch_ids']))

    def read(self, record_id, start, library_sha256, *, packages=(), source_urls=(), patch_ids=()):
        """Version-bound complete reference projection, never a raw policy bypass."""
        mode = os.getenv('EVIDENT_HISTORY_MODE', 'enriched')
        if mode == 'off':
            return {'status': 'disabled'}
        try:
            policy = os.getenv('EVIDENT_HISTORY_METHODS', 'show')
            if mode != 'enriched' or policy not in {'show', 'hide'}:
                raise ValueError('invalid_history_mode_or_method_policy')
            if type(start) is not int or start < 0:
                raise ValueError('invalid_reference_offset')
            manifest, (indexed, _, _) = self._load()
            if library_sha256 != manifest['sha256']:
                raise ValueError('stale_reference_version')
            exclusions = self._exclusions(packages, source_urls, patch_ids)
            row = next((r for r, _ in indexed if r['id'] == record_id), None)
            if row is None or self._blocked(row, exclusions):
                raise ValueError('reference_not_found_or_excluded')
            content = json.dumps(self._view(row, set(), policy == 'show', bounded=False), ensure_ascii=False, sort_keys=True)
            if start >= len(content):
                raise ValueError('reference_offset_outside_content')
            end = min(start + 4000, len(content))
            return {'status': 'read', 'id': record_id, 'library_sha256': manifest['sha256'],
                    'corpus_version': manifest['corpus_version'], 'methods_hidden': policy == 'hide',
                    'content_sha256': hashlib.sha256(content.encode('utf-8')).hexdigest(),
                    'content_characters': len(content), 'start': start, 'content': content[start:end],
                    'next_start': end if end < len(content) else None, 'current_repair_verified': False}
        except (OSError, ValueError, TypeError, KeyError) as exc:
            return {'status': 'unavailable', 'errors': [{'reason': str(exc)[:200]}]}

    def search(self, query_log, *, packages=(), source_urls=(), patch_ids=(), limit=3):
        result = {'status': 'no_match', 'matches': [], 'errors': [], 'current_repair_verified': False}
        mode = os.getenv('EVIDENT_HISTORY_MODE', 'enriched')
        if mode == 'off':
            return {**result, 'status': 'disabled'}
        try:
            if mode != 'enriched' or os.getenv('EVIDENT_HISTORY_METHODS', 'show') not in {'show', 'hide'}:
                raise ValueError('invalid_history_mode_or_method_policy')
            manifest, (indexed, weights, norms) = self._load()
            exclusions = self._exclusions(packages, source_urls, patch_ids)
            result.update(library_sha256=manifest['sha256'], corpus_version=manifest['corpus_version'],
                          records=manifest['records'], exclusions=exclusions)
            query = (terms(diagnostic(query_log[:12000])) - LOG_STOP) & weights.keys()
            query_norm = math.sqrt(sum(weights[t] ** 2 for t in query))
            ranked = []
            for row, tokens in indexed:
                if self._blocked(row, exclusions):
                    continue
                overlap = query & tokens
                if not overlap or not query_norm or not norms[row['id']]:
                    continue
                score = sum(weights[t] ** 2 for t in overlap) / (query_norm * norms[row['id']])
                if score >= 0.05:
                    ranked.append((score, row))
            ranked.sort(key=lambda item: (-item[0], item[1]['id']))
            show = os.getenv('EVIDENT_HISTORY_METHODS', 'show') != 'hide'
            result['matches'] = [{**self._view(row, query, show), 'similarity': round(score, 6),
                                  'library_sha256': manifest['sha256'], 'corpus_version': manifest['corpus_version']}
                                 for score, row in ranked[:min(max(limit, 1), 3)]]
            if result['matches']:
                result['status'] = 'matched'
        except (OSError, ValueError, TypeError, KeyError) as exc:
            result.update(status='unavailable', matches=[], errors=[{'reason': str(exc)[:200]}])
        return result
