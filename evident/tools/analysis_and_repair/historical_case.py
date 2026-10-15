"""Retrieve historical evidence without presenting it as current repair success."""
import csv
import json
import os
import re
from pathlib import Path
from typing import List, Dict, Any

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from config_utils import get_path, load_config
from tools.analysis_and_repair.history_data import (
    BUILD_DOMAINS, FEEDBACK_STATUSES, NO_CONFIRMED_METHOD, clean_text,
    patch_ids_overlap, original_fields_fingerprint,
)

# Generic log syntax must not match unrelated errors or elapsed-time markers.
LOG_STOP_WORDS = sorted(set('package stage error failed failure fail warning info debug none null nan no not found named module modules command line option build building runtime src code exit status could cannot bad the a an e of for from to by in is are was with and or it on this that as at be has have but needed nothing provides installed requested anyway file'.split()))


def diagnostic_text(value):
    """Separate explicitly marked remedy prose from diagnostic excerpts in both arms.

    Some issue quotes include a log followed by a proposed fix. Using the same
    diagnostic projection for show/hide prevents that fix leaking via the log.
    Original source text stays in the knowledge file and method evidence.
    """
    text = clean_text(value)
    remedy = re.search(r'(?im)\bto fix (?:it|this|the (?:issue|problem|error))\b|'
                       r'^\s*(?:#{1,6}\s*)?(?:possible solution|solution|workaround|prefer)\s*[:：]|'
                       r'^\s*(?:修复方法|解决方法|解决方案|建议修改)\s*[:：]', text)
    return text[:remedy.start()].rstrip() if remedy else text


class HistoricalCaseRetriever:
    def __init__(self):
        self.vectorizer = TfidfVectorizer(stop_words=LOG_STOP_WORDS,
                                        token_pattern=r'(?u)\b[a-zA-Z_][\w.-]*\b')
        self.cases = []
        self.case_vectors = None

    def add_case(self, case_id: str, log_description: str, root_cause: str,
                 solution: str, metadata: Dict = None):
        self.cases.append({'id': case_id, 'log_description': log_description,
                           'root_cause': root_cause, 'solution': solution,
                           'metadata': metadata or {}})

    def load_from_csv(self, csv_path: str):
        """Legacy comparison input has no concrete confirmed repair method."""
        with Path(csv_path).open(encoding='utf-8-sig', newline='') as stream:
            for index, row in enumerate(csv.DictReader(stream)):
                package, stage, log, category = [clean_text(row.get(k)) for k in (
                    'software_package_name', 'error_stage', 'error_log_content', 'predefined_error_categories')]
                if not any((package, stage, log, category)):
                    continue
                self.add_case(f'{package}_{stage}_{index}',
                              f'Package: {package}, Stage: {stage}, Error: {log}', None,
                              NO_CONFIRMED_METHOD, {'software_package_name': package,
                              'error_stage': stage, 'predefined_error_categories': category,
                              'input_kind': 'legacy_csv', 'source_row': index + 2,
                              'original_fields_sha256': original_fields_fingerprint(row),
                              'source_identity_confirmed': False})

    def attach_legacy_provenance(self, reviewed_path):
        side_table = HistoricalCaseRetriever()
        side_table.load_from_jsonl(reviewed_path)
        by_row = {c['metadata']['source_row']: c for c in side_table.cases}
        for case in self.cases:
            mapped = by_row.get(case['metadata']['source_row'])
            if mapped and mapped['metadata'].get('original_fields_sha256') == case['metadata']['original_fields_sha256']:
                for key in ('source_url', 'patch_ids', 'domain', 'source_identity_scope'):
                    case[key] = mapped.get(key)
                case['metadata']['source_identity_confirmed'] = True

    def load_from_jsonl(self, path: str, *, selected_only: bool = False):
        with Path(path).open(encoding='utf-8-sig') as stream:
            for line_number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                data = json.loads(line)
                if (data.get('schema_version') != 1 or data.get('source_identity_confirmed') is not True
                        or data.get('domain') not in BUILD_DOMAINS or not data.get('id')
                        or not data.get('source_url') or not isinstance(data.get('methods'), list)):
                    raise ValueError(f'Unreviewed or invalid historical record at line {line_number}')
                if selected_only and not data.get('selected'):
                    continue
                description = f"Package: {data.get('package_name', '')}, Stage: {data.get('stage', '')}, Error: {diagnostic_text(data.get('error_log'))} {diagnostic_text(data.get('title'))}"
                self.add_case(data['id'], description, data.get('root_cause'), NO_CONFIRMED_METHOD,
                              {'software_package_name': data.get('package_name', ''),
                               'error_stage': data.get('stage', ''), 'predefined_error_categories': data.get('category', ''),
                               'source_row': data.get('source_row'), 'input_kind': 'reviewed_jsonl',
                               'issue_number': data.get('issue_number'),
                               'selected': data.get('selected') is True,
                               'source_url': data.get('source_url'),
                               'original_fields_sha256': data.get('original_fields_sha256'),
                               'source_identity_confirmed': True})
                self.cases[-1].update({k: data.get(k) for k in (
                    'source_url', 'domain', 'methods', 'applicability', 'patch_ids',
                    'case_kind', 'missing_materials', 'root_cause_evidence', 'source_record_sha256',
                    'source_identity_scope', 'source_match_basis', 'source_snapshot', 'log_evidence')})
                self.cases[-1]['log_evidence'] = [
                    {**entry, 'quote': diagnostic_text(entry.get('quote'))}
                    for entry in data.get('log_evidence', []) if isinstance(entry, dict)
                ]

    def build_index(self):
        if not self.cases:
            return
        self.case_vectors = self.vectorizer.fit_transform([c['log_description'] for c in self.cases])

    def search(self, query_log: str, top_k: int = 5, category_filter: List[str] = None,
               *, min_similarity: float = 0.05, exclude_packages=None,
               exclude_source_urls=None, exclude_patch_ids=None,
               include_methods: bool = True, require_confirmed_identity: bool = False) -> List[Dict[str, Any]]:
        if not clean_text(query_log) or not self.cases:
            return []
        if self.case_vectors is None:
            raise ValueError('Index is not built, please call build_index method first')
        similarities = cosine_similarity(self.vectorizer.transform([query_log]), self.case_vectors)[0]
        blocked_packages = {clean_text(p).casefold() for p in exclude_packages or []}
        blocked_sources, blocked_patches = set(exclude_source_urls or []), set(exclude_patch_ids or [])
        results = []
        for case, score in zip(self.cases, similarities):
            meta = case['metadata']
            if score <= 0 or score < min_similarity:
                continue
            if category_filter and meta.get('predefined_error_categories') not in category_filter:
                continue
            if not meta.get('source_identity_confirmed') and (blocked_sources or blocked_patches or require_confirmed_identity):
                continue
            if (meta.get('software_package_name', '').casefold() in blocked_packages
                    or case.get('source_url') in blocked_sources
                    or patch_ids_overlap(blocked_patches, case.get('patch_ids') or [])):
                continue
            methods, candidates = [], []
            for original in (case.get('methods') or []) if include_methods else []:
                item = dict(original)
                item.update(current_repair_verified=False, independent_reproduction='未复现')
                confirmed = bool(item.get('historical_effect_confirmed') is True
                                 and item.get('effect_status') in FEEDBACK_STATUSES and item.get('evidence'))
                item['historical_effect_confirmed'] = confirmed
                (methods if confirmed else candidates).append(item)
            solution = NO_CONFIRMED_METHOD
            if methods:
                solution = '\n'.join(f"历史参考（{m['effect_status']}，当前未验证）：{m['action']}；适用范围：{m['scope']}" for m in methods)
            results.append({
                'id': case['id'], 'log_description': case['log_description'],
                'root_cause': case['root_cause'], 'solution': solution, 'similarity': float(score),
                'metadata': meta, 'source_url': case.get('source_url'), 'domain': case.get('domain'),
                'methods': methods, 'candidate_methods': candidates,
                'applicability': case.get('applicability') or {},
                'missing_materials': (case.get('missing_materials') or []) if include_methods else [],
                'case_kind': case.get('case_kind'),
                'verification_status': '未独立复现；历史反馈不代表当前修复成功',
                'current_repair_verified': False,
                'root_cause_evidence': (case.get('root_cause_evidence') or []) if include_methods else [],
                'log_evidence': case.get('log_evidence') or [],
                'source_identity_scope': case.get('source_identity_scope'),
                'source_match_basis': case.get('source_match_basis'),
                'source_record_sha256': case.get('source_record_sha256'),
                'patch_ids': case.get('patch_ids') or [],
            })
        results.sort(key=lambda x: x['similarity'], reverse=True)
        return results[:max(0, top_k)]


def historical_case_retriever(query_log: str, *, library: str = None):
    """Default to reviewed build history; curated uses the reviewed selection manifest."""
    config = load_config()
    settings = config.get('history_retrieval', {}) or {}
    mode = os.getenv('EVIDENT_HISTORY_MODE', settings.get('mode', 'enriched'))
    if mode == 'off':
        return []
    if mode not in {'enriched', 'curated', 'legacy'}:
        raise ValueError(f'Invalid EVIDENT_HISTORY_MODE: {mode}')
    if library == 'curated':
        # A legacy control must not gain access to methods through a second tool.
        if mode == 'legacy':
            return []
        mode = 'curated'
    retriever = HistoricalCaseRetriever()
    if mode == 'legacy':
        retriever.load_from_csv(get_path(config, 'history_soluction'))
        reviewed = os.getenv('EVIDENT_HISTORY_DATA_PATH') or get_path(config, 'history_enriched')
        if reviewed and Path(reviewed).is_file():
            retriever.attach_legacy_provenance(reviewed)
    else:
        path = os.getenv('EVIDENT_HISTORY_DATA_PATH') or get_path(config, 'history_enriched')
        if not path:
            raise ValueError('Reviewed historical data path is not configured')
        retriever.load_from_jsonl(path)
        if mode == 'curated':
            manifest_path = get_path(config, 'history_selection')
            if not manifest_path:
                raise ValueError('Curated selection path is not configured')
            manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8-sig'))
            entries = manifest.get('cases')
            if (manifest.get('schema_version') != 1 or not isinstance(entries, list)
                    or not entries or any(not isinstance(x, dict) for x in entries)):
                raise ValueError('Invalid curated selection manifest')
            issues = [entry.get('issue_number') for entry in entries]
            if (any(type(issue) is not int or issue <= 0 for issue in issues)
                    or len(set(issues)) != len(issues)):
                raise ValueError('Invalid or duplicate curated issue reference')
            selected = []
            for issue in issues:
                # This only selects already-reviewed records. It never establishes
                # source identity from a matching issue number.
                matches = [case for case in retriever.cases
                           if case['metadata'].get('issue_number') == issue]
                if len(matches) != 1 or matches[0]['metadata'].get('selected') is not True:
                    raise ValueError(f'Curated issue {issue} lacks a unique reviewed selected record')
                selected.append(matches[0])
            retriever.cases = selected
    exclusions = {}
    exclusion_path = os.getenv('EVIDENT_HISTORY_EXCLUSIONS_PATH')
    if exclusion_path:
        exclusions = json.loads(Path(exclusion_path).read_text(encoding='utf-8-sig'))
    retriever.build_index()
    results = retriever.search(query_log, top_k=3, min_similarity=float(settings.get('min_similarity', 0.05)),
                            exclude_packages=exclusions.get('packages', []),
                            exclude_source_urls=exclusions.get('source_urls', []),
                            exclude_patch_ids=exclusions.get('patch_ids', []),
                            require_confirmed_identity=bool(exclusions.get('require_confirmed_identity')),
                            include_methods=os.getenv('EVIDENT_HISTORY_METHODS', 'show') != 'hide')
    for result in results:
        result['knowledge_library'] = 'curated_cases' if mode == 'curated' else 'build_history'
    return results


def curated_case_retriever(query_log: str):
    """Retrieve selected methods with scope, provenance, feedback and remaining gaps."""
    return historical_case_retriever(query_log, library='curated')
