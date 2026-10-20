"""Offline architecture references; immutable CSVs, bounded excerpts and provenance."""
from collections import Counter
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re

from .architecture import normalize_arch

TOKEN = re.compile(r'--?[A-Za-z][A-Za-z0-9_=.+-]*|[A-Za-z_][A-Za-z0-9_.+-]*|[\u3400-\u9fff]+')
URL = re.compile(r'https?://[^\s<>\]\)"\u3000-\uffff]+')
STOP = set('a an the and or of in on for to from with is are be as by at not no such '
           'error errors fatal warning failed failure compilation compile compiling build '
           'building file directory reference undefined target source architecture code '
           'this that it use using can may should could does do support supported '
           'x86_64 amd64 aarch64 arm64 riscv64 riscv risc-v'.split())


def terms(text):
    result = set()
    for token in TOKEN.findall(text.lower()):
        token = token.rstrip('.+-')
        if re.fullmatch(r'[\u3400-\u9fff]+', token):
            result.update(token[i:i + 2] for i in range(len(token) - 1))
        elif len(token) >= 3 and token not in STOP:
            result.add(token)
            if token.startswith('-') and '=' in token:
                result.add(token.split('=', 1)[0])
    return result


def excerpt(content, query, size=2000):
    if len(content) <= size:
        return content
    paragraphs = content.split('\n\n')
    best = max(paragraphs, key=lambda p: len(terms(p) & query))
    # Preserve an introduction plus the most relevant paragraph. URLs are also
    # returned separately, so truncation never loses their provenance.
    head = content[:500]
    positions = [best.lower().find(t) for t in query if t in best.lower()]
    start = max(0, min(positions, default=0) - 300)
    return (head + '\n[...]\n' + best[start:start + size - len(head) - 10])[:size]


class ArchitectureKnowledge:
    def __init__(self, root=None, *, enabled=None, include_local_cases=None):
        self.root = Path(root) if root is not None else Path(__file__).with_name('knowledge_data')
        self.enabled = os.getenv('EVIDENT_KNOWLEDGE', 'on') != 'off' if enabled is None else enabled
        self.include_local_cases = (os.getenv('EVIDENT_KNOWLEDGE_LOCAL_CASES', 'off') == 'on'
                                    if include_local_cases is None else include_local_cases)
        self.cache = {}

    def _manifest(self):
        manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        if (not isinstance(manifest, dict) or manifest.get('schema_version') != 1
                or not isinstance(manifest.get('corpus_version'), str) or not manifest['corpus_version']
                or not isinstance(manifest.get('libraries'), dict)
                or set(manifest['libraries']) != {'riscv64', 'aarch64', 'x86_64'}):
            raise ValueError('invalid_knowledge_manifest')
        for spec in manifest['libraries'].values():
            if (not isinstance(spec, dict) or not isinstance(spec.get('file'), str)
                    or Path(spec['file']).name != spec['file']
                    or not isinstance(spec.get('sha256'), str) or not re.fullmatch('[0-9a-f]{64}', spec['sha256'])
                    or type(spec.get('records')) is not int or spec['records'] <= 0
                    or not isinstance(spec.get('local_case_hashes', []), list)
                    or any(not isinstance(h, str) or not re.fullmatch('[0-9a-f]{64}', h) for h in spec.get('local_case_hashes', []))
                    or not isinstance(spec.get('default_sources', []), list)
                    or any(not isinstance(u, str) or not u.startswith(('https://', 'http://')) for u in spec.get('default_sources', []))):
                raise ValueError('invalid_knowledge_library_manifest')
        return manifest

    def _load(self, arch, spec):
        path = self.root / spec['file']
        if path.is_symlink() or not path.resolve().is_relative_to(self.root.resolve()):
            raise ValueError('invalid_knowledge_path')
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != spec['sha256']:
            raise ValueError('knowledge_hash_mismatch')
        key = (arch, digest)
        if key not in self.cache:
            reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''))
            if reader.fieldnames != ['title', 'content']:
                raise ValueError('invalid_knowledge_columns')
            rows = list(reader)
            if len(rows) != spec['records'] or any(set(r) != {'title', 'content'} or not r['title'] or not r['content'] for r in rows):
                raise ValueError('invalid_knowledge_records')
            records = []
            for row in rows:
                content_hash = hashlib.sha256(row['content'].encode('utf-8')).hexdigest()
                records.append({**row, 'content_sha256': content_hash,
                                'terms': terms(row['title'] + '\n' + row['content'])})
            self.cache[key] = (records, Counter(t for r in records for t in r['terms']))
        return self.cache[key]

    def search(self, query, target, source, limit=3):
        result = {'status': 'no_match', 'matches': [], 'searched_libraries': [],
                  'local_cases_enabled': self.include_local_cases, 'errors': []}
        if not self.enabled:
            return {**result, 'status': 'disabled'}
        try:
            manifest = self._manifest()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return {**result, 'status': 'unavailable', 'errors': [{'reason': str(exc)[:180]}]}
        result['corpus_version'] = manifest['corpus_version']
        query_terms = terms(query[:12000])
        groups = []
        for arch in dict.fromkeys((normalize_arch(target), normalize_arch(source))):
            role = 'target' if arch == normalize_arch(target) else 'source'
            try:
                spec = manifest['libraries'][arch]
                records, frequencies = self._load(arch, spec)
                excluded = set(spec.get('local_case_hashes', [])) if not self.include_local_cases else set()
                ranked = []
                for record in records:
                    if record['content_sha256'] in excluded:
                        continue
                    overlap = record['terms'] & query_terms
                    if not overlap:
                        continue
                    exact = {t for t in overlap if '_' in t or t.startswith('-') or any(c.isdigit() for c in t)}
                    lexical = sum(math.log(1 + len(records) / (1 + frequencies[t])) for t in overlap)
                    if not exact and len(overlap) < 2 and lexical < 3:
                        continue
                    score = 10 * len(exact) + lexical / math.sqrt(1 + len(record['terms']) / 100)
                    urls = list(dict.fromkeys(u.rstrip('.,;') for u in URL.findall(record['content'])))
                    snippet = excerpt(record['content'], query_terms)
                    ranked.append({'id': arch + ':' + spec['sha256'] + ':' + record['content_sha256'],
                                   'architecture': arch, 'role': role, 'title': record['title'],
                                   'content': snippet, 'truncated': len(snippet) < len(record['content']),
                                   'content_characters': len(record['content']),
                                   'content_sha256': record['content_sha256'], 'library_sha256': spec['sha256'],
                                   'library_file': spec['file'], 'sources': urls or spec.get('default_sources', []),
                                   'attribution_scope': 'entry' if urls else 'library',
                                   'local_repair_case': record['content_sha256'] in spec.get('local_case_hashes', []),
                                   'score': round(score, 6), 'exact_symbols': sorted(exact)})
                ranked.sort(key=lambda h: (-h['score'], h['id']))
                groups.append(ranked)
                result['searched_libraries'].append({'architecture': arch, 'role': role, 'file': spec['file'],
                    'sha256': spec['sha256'], 'records': len(records),
                    'eligible_records': sum(r['content_sha256'] not in excluded for r in records)})
            except (OSError, ValueError, KeyError, TypeError) as exc:
                groups.append([])
                result['errors'].append({'architecture': arch, 'reason': str(exc)[:180]})
        # Reserve room for both sides without comparing differently sized corpora's
        # raw scores. Do not force an irrelevant target hit when none qualified.
        candidates = groups[0][:2] + (groups[1][:1] if len(groups) > 1 else [])
        candidates += [h for group in groups for h in group]
        seen = set()
        for hit in candidates:
            if hit['content_sha256'] not in seen:
                seen.add(hit['content_sha256'])
                result['matches'].append(hit)
            if len(result['matches']) >= min(max(limit, 1), 5):
                break
        if result['matches']:
            result['status'] = 'partial' if result['errors'] else 'matched'
        elif result['errors']:
            result['status'] = 'unavailable'
        return result

    def read(self, record_id, start, target, source):
        if not self.enabled:
            return {'status': 'disabled'}
        if type(start) is not int or start < 0:
            raise ValueError('invalid_reference_offset')
        arch, library_hash, content_hash = record_id.split(':')
        if arch not in {normalize_arch(target), normalize_arch(source)}:
            raise ValueError('reference_outside_case_architectures')
        manifest = self._manifest()
        spec = manifest['libraries'][arch]
        if library_hash != spec['sha256']:
            raise ValueError('stale_reference_version')
        if not self.include_local_cases and content_hash in spec.get('local_case_hashes', []):
            raise ValueError('local_reference_disabled')
        records, _ = self._load(arch, spec)
        record = next((r for r in records if r['content_sha256'] == content_hash), None)
        if record is None or start >= len(record['content']):
            raise ValueError('reference_not_found_or_offset_outside_content')
        end = min(start + 4000, len(record['content']))
        urls = list(dict.fromkeys(u.rstrip('.,;') for u in URL.findall(record['content'])))
        return {'status': 'read', 'id': record_id, 'architecture': arch, 'title': record['title'],
                'library_sha256': library_hash, 'content_sha256': content_hash,
                'sources': urls or spec.get('default_sources', []),
                'attribution_scope': 'entry' if urls else 'library',
                'start': start, 'content': record['content'][start:end],
                'next_start': end if end < len(record['content']) else None}
