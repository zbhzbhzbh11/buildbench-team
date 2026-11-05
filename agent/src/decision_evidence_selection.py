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

VERSION = 'decision-evidence.2'
FOCUS_LIMIT = 4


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
        self.active_ids = set()
        self.hypotheses_total = 0
        self.omitted_hypothesis_details = []
        evidence = state.get('evidence', {})
        hypotheses = state.get('hypotheses', [])
        self.hypotheses_total = len(hypotheses)
        if not hypotheses:
            self.fallback = 'no_hypotheses'
            return
        focus = state.get('focus')
        issue = state.get('issues', {}).get(focus) if focus else None
        issue_ids = set(issue.get('evidence_ids', [])) if isinstance(issue, dict) else set()
        probes = state.get('probe_history', [])
        explicit_ids, inherited_ids, unknown_origin_ids = set(), set(), set()
        if isinstance(issue, dict):
            for probe in probes:
                if probe.get('issue_id') != focus:
                    continue
                if probe.get('association') == 'explicit':
                    explicit_ids.update(probe.get('evidence_ids', []))
                elif probe.get('association') == 'inherited_focus':
                    inherited_ids.update(probe.get('evidence_ids', []))
            if not probes:
                # Legacy membership records did not preserve whether a probe
                # explicitly named this issue or merely inherited its focus.
                unknown_origin_ids = {eid for eid, ref in evidence.items()
                                      if focus in ref.get('issue_ids', [])}
        modified_paths = set(state.get('modified_paths', []))

        def association(row):
            ids = row.get('support_ids', []) + row.get('counter_ids', [])
            if issue_ids.intersection(ids):
                return 0, 'explicit_issue', 'current_issue_evidence_ids'
            if explicit_ids.intersection(ids):
                return 0, 'explicit_issue', 'explicit_probe'
            if inherited_ids.intersection(ids):
                return 1, 'inherited_focus', 'inherited_probe'
            if unknown_origin_ids.intersection(ids):
                return 1, 'controller_rule', 'evidence_issue_membership_unknown_origin'
            if any(evidence.get(eid, {}).get('path') in modified_paths for eid in ids):
                return 2, 'modified_path_overlap', 'current_candidate_modified_paths'
            return None, 'controller_rule', 'no_active_association'

        associated = [(row, association(row)) for row in hypotheses]
        best = min((meta[0] for _, meta in associated if meta[0] is not None), default=None)
        # Only the best available association tier receives priority. Input
        # order breaks ties deterministically; status/revision/recency do not.
        selected, excluded = [], []
        for row, meta in associated:
            priority, origin, source = meta
            if best is not None and priority == best and len(selected) < FOCUS_LIMIT:
                selected.append(row)
                self.active_ids.add(row['id'])
                self.focus.append({'id': row['id'], 'association': origin, 'association_source': source,
                    'priority': priority, 'judgment': 'model_reported_not_proof',
                    'gaps': deepcopy(row.get('gaps', []))})
            else:
                excluded.append(row)
                self.omitted_hypothesis_details.append({'id': row['id'], 'association': origin,
                    'association_source': source, 'priority': priority,
                    'reason': ('no_active_association' if priority is None else
                               'focus_limit' if priority == best else 'lower_association_tier')})
        if not selected:
            self.fallback = 'no_active_association'

        turns = []
        # Keep active references ahead of excluded references in the audit while
        # preserving support/counter and multi-hypothesis round-robin turns.
        for rows in (selected, excluded):
            queues = []
            for row in rows:
                queue = []
                for support, counter in zip_longest(row.get('support_ids', []), row.get('counter_ids', [])):
                    for role, eid in [('support', support), ('counter', counter)]:
                        if eid:
                            queue.append((eid, role, row['id']))
                queues.append(queue)
            turns.extend(zip_longest(*queues))
        by_id = {}
        for turn in turns:
            for item in turn:
                if item is None:
                    continue
                eid, role, hid = item
                link = {'hypothesis': hid, 'role': role, 'association': 'explicit_reference',
                        'focus_selected': hid in self.active_ids}
                if eid in by_id:
                    by_id[eid]['links'].append(link)
                    by_id[eid]['focus_selected'] |= hid in self.active_ids
                    continue
                ref = deepcopy(evidence.get(eid, {'id': eid, 'kind': 'unknown'}))
                record = {'id': eid, 'locator': {k: ref[k] for k in
                    ('kind', 'path', 'sha256', 'offset', 'end_offset', 'line') if k in ref},
                    'links': [link], 'focus_selected': hid in self.active_ids,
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
        for turn in zip_longest(*(r['units'] for r in self.references if r['focus_selected'])):
            for key in turn:
                if key is not None and key not in self.order:self.order.append(key)
        if selected and not self.order:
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
                'active_hypothesis_ids': [row['id'] for row in self.focus],
                'hypotheses_total': self.hypotheses_total, 'focus_limit': FOCUS_LIMIT,
                'omitted_hypotheses': len(self.omitted_hypothesis_details),
                'omitted_hypothesis_details': deepcopy(self.omitted_hypothesis_details),
                'references': deepcopy(self.references), 'fallback_reason': self.fallback,
                'association_is_proof': False, 'sent_is_correctly_used': False}
