"""Deterministic ordering of observed raw evidence, never a causal oracle.

No filesystem or model access. Hidden receipts can regain visibility only when
their matching raw bytes are actually projected again. Stale evidence cannot.
"""
from copy import deepcopy
import json
import re
from itertools import zip_longest
from .common import digest
from .inquiry_state import covers

VERSION = 'decision-evidence.1'


def raw_log_hashes(items):
    result={}
    for item in items:
        raw=item.get('content') if item.get('role') in ('user','tool') else item.get('output') if item.get('type')=='function_call_output' else None
        try:data=json.loads(raw)
        except (TypeError,ValueError):continue
        if not isinstance(data,dict):continue
        rows=list(data.get('log_evidence',[]))+list(data.get('lines',[]))
        for line in data.get('text','').splitlines():
            match=re.match(r'^(\d+): (.*)',line)
            if match:rows.append({'line':int(match[1]),'text':match[2],
                                  'truncated':match[2].endswith(' [line truncated]')})
        for row in rows:
            if type(row.get('line')) is int and not row.get('truncated'):
                result.setdefault(row['line'],set()).add(digest(row.get('text','').encode()))
    return result


def source_key(ref):
    return ('source', ref['path'], ref['sha256'], ref['offset'], ref['end_offset'])


class DecisionSelection:
    def __init__(self, state, sources, logs, log_sha256):
        state = state or {}
        self.references = []
        self.order = []
        self.focus = []
        self.fallback = None
        self.sources = sources
        self.logs = logs
        self.log_sha256 = log_sha256
        evidence = state.get('evidence', {})
        hypotheses = state.get('hypotheses', [])
        if not hypotheses:
            self.fallback = 'no_hypotheses'
            return
        focus = state.get('focus')
        focused_ids = set(state.get('issues', {}).get(focus, {}).get('evidence_ids', []))
        paths = set(state.get('paths', []))

        def rank(row):
            ids = row.get('support_ids', []) + row.get('counter_ids', [])
            if any(i in focused_ids or focus and focus in evidence.get(i, {}).get('issue_ids', []) for i in ids):
                return 0
            if any(evidence.get(i, {}).get('path') in paths for i in ids):
                return 1
            return 2

        queues = []
        for row in sorted(hypotheses, key=rank):  # Stable: never rank model confidence or recency.
            association = ('inherited_focus' if rank(row) == 0 else
                           'path_overlap' if rank(row) == 1 else 'controller_rule_stable_order')
            self.focus.append({'id': row['id'], 'association': association,
                               'priority': rank(row),
                               'judgment': 'model_reported_not_proof', 'gaps': deepcopy(row.get('gaps', []))})
            queue = []
            for support, counter in zip_longest(row.get('support_ids', []), row.get('counter_ids', [])):
                for role, eid in [('support', support), ('counter', counter)]:
                    if eid:
                        queue.append((eid, role, row['id']))
            queues.append(queue)
        by_id = {}
        for turn in zip_longest(*queues):
            for item in turn:
                if item is None:
                    continue
                eid, role, hid = item
                if eid in by_id:
                    by_id[eid]['links'].append({'hypothesis': hid, 'role': role, 'association': 'explicit_reference'})
                    continue
                ref = deepcopy(evidence.get(eid, {'id': eid, 'kind': 'unknown'}))
                record = {'id': eid, 'locator': {k: ref[k] for k in
                    ('kind', 'path', 'sha256', 'offset', 'end_offset', 'line') if k in ref},
                    'links': [{'hypothesis': hid, 'role': role, 'association': 'explicit_reference'}],
                    'previously_visible': bool(ref.get('visible')), 'historical': bool(ref.get('stale')),
                    'text_sha256': ref.get('text_sha256'), 'raw_visibility': 'omitted',
                    'visibility': 'omitted', 'reason': 'budget_or_missing_raw', 'units': []}
                by_id[eid] = record
                self.references.append(record)
                if ref.get('stale'):
                    record['reason'] = 'stale_historical_reference'
                    continue
                if ref.get('kind') == 'source':
                    matching = [r for r in sources if r['path'] == ref.get('path') and
                        r['sha256'] == ref.get('sha256') and r['offset'] < ref['end_offset'] and
                        r['end_offset'] > ref['offset']]
                    record['units'] = [source_key(r) for r in matching]
                elif ref.get('kind') == 'log':
                    line = logs.get(ref.get('line'), {})
                    if (ref.get('sha256') == log_sha256 and line and not line.get('truncated') and
                            digest(line.get('text', '').encode()) == ref.get('text_sha256')):
                        record['units'] = [('log', ref['line'])]
                else:
                    record['reason'] = 'not_raw_source_or_log'
        # Large supporting ranges cannot consume all turns before a small
        # contrary observation has its first opportunity.
        for turn in zip_longest(*(r['units'] for r in self.references)):
            for key in turn:
                if key is not None and key not in self.order:self.order.append(key)
        if not self.order:
            self.fallback = 'no_available_raw_references'

    def marker(self):
        # Bounded locator index only; full links, gaps and outcomes stay in audit.
        refs = self.references[:8]
        return {'scope': 'model_links_not_causal_proof_no_read_authority',
                'references': [{'id': r['id'], **r['locator'],
                                **({'historical':True} if r['historical'] else {}),
                                'visibility': 'omitted'} for r in refs],
                'omitted_index_entries': len(self.references) - len(refs)}

    def finish(self, visible, log_hashes, marker=None):
        for record in self.references:
            ref = record['locator']
            if ref.get('kind') == 'log':
                shown = (ref.get('sha256')==self.log_sha256 and
                         record['text_sha256'] in log_hashes.get(ref['line'],set()))
                partial = False
            elif ref.get('kind') == 'source':
                ranges = [(r['offset'], r['end_offset']) for r in visible
                          if r['path'] == ref['path'] and r['sha256'] == ref['sha256']]
                shown = covers(ranges, ref['offset'], ref['end_offset'])
                partial = any(a < ref['end_offset'] and b > ref['offset'] for a, b in ranges)
            else:continue
            record['raw_visibility'] = 'visible' if shown else 'partial' if partial else 'omitted'
            if record['historical']:
                continue  # Historical raw can be visible, never current evidence.
            record['visibility'] = 'visible' if shown else 'partial' if partial else 'omitted'
            record['reason'] = 'raw_in_request' if shown else 'partial_raw_in_request' if partial else 'budget'
        if marker:
            outcomes = {r['id']: r for r in self.references}
            for ref in marker['references']:
                ref['visibility'] = outcomes[ref['id']]['visibility']

    def audit(self, limit, used):
        return {'strategy_version': VERSION, 'enabled': True, 'input_history_budget': limit,
                'actual_history_bytes': used, 'focus_hypotheses': self.focus,
                'references': deepcopy(self.references), 'fallback_reason': self.fallback,
                'association_is_proof': False, 'sent_is_correctly_used': False}
