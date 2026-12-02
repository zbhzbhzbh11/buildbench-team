"""Rebuild model context from observed facts; never trim the complete audit.

Source ranges are character offsets, matching SourceTools. Model-visible source
is separately tracked: a coverage receipt is not a substitute for exact text.
"""
from __future__ import annotations

import fnmatch
import json
import re
from copy import deepcopy

from .common import AgentError, digest, json_bytes


def merged(ranges):
    result = []
    for start, end in sorted(ranges):
        if result and start <= result[-1][1]:
            result[-1][1] = max(end, result[-1][1])
        else:
            result.append([start, end])
    return result


def amount(ranges):
    return sum(end-start for start, end in merged(ranges))


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


class ContextManager:
    def __init__(self, initial, log_sha256, diagnosis, candidate):
        self.initial = deepcopy(initial)
        self.audit = [{'role': 'user', 'content': encoded(initial)}]
        self.groups = []
        self.sources = {}
        self.current_versions = {}
        self.log_sha256 = log_sha256
        self.log_ranges = []
        self.log_windows = {}
        self.diagnosis = deepcopy(diagnosis)
        self.candidate = deepcopy(candidate)
        self.knowledge = {}
        self.searches = set()
        self.listed = set()
        self.discovered_files = {}
        self.last_receipts = []
        self.edit_receipts = []
        self.latest_source_targets = set()
        self.latest_log_window = None
        self.last_actions = []
        self.last_error = None
        self.visible = {}
        self.sequence = 0
        self.last_rebuild = {}
        self.workflow = {}
        self.visible_log_lines = set()
        for receipt in initial.get('log_windows', []):
            self._log(receipt)

    def _log(self, receipt):
        numbers = [int(n) for n in re.findall(r'(?m)^(\d+):', receipt.get('text', ''))]
        start = receipt.get('line_start', 1)
        end = max(numbers)+1 if numbers else start
        old = amount(self.log_ranges)
        self.log_ranges = merged(self.log_ranges + [[start, end]])
        identity = f'{self.log_sha256}:{start}:{end}'
        self.log_windows[identity] = {**deepcopy(receipt), 'id': identity, 'line_end': end}
        self.latest_log_window = identity
        return amount(self.log_ranges)-old

    def sync(self, versions):
        """Discard facts and diagnoses whose versions no longer match disk."""
        self.current_versions = deepcopy(versions)
        removed = {p for p, value in self.sources.items() if versions.get(p) != value['sha256']}
        for path in removed:
            self.sources.pop(path, None)
            self.visible.pop(path, None)
        refs = self.diagnosis.get('source_versions', {})
        if any(versions.get(p) != h for p, h in refs.items()):
            self.diagnosis = {'stage': self.diagnosis.get('stage', 'unknown'),
                'status': 'stale_after_source_change', 'hypothesis': 'Previous source-dependent hypothesis requires rechecking.',
                'supporting_evidence': [], 'opposing_evidence': [],
                'missing_information': ['Read current edited source before further source-dependent decisions.'],
                'next_step': 'Read affected current source.', 'source_versions': {}}

    def _source(self, path, version, start, text, total=None):
        self.sequence += 1
        state = self.sources.get(path)
        if state is None or state['sha256'] != version:
            state = self.sources[path] = {'sha256': version, 'observed_ranges': [], 'fragments': [], 'total': total}
        if total is not None:
            state['total'] = total
        end = start+len(text)
        before = amount(state['observed_ranges'])
        state['observed_ranges'] = merged(state['observed_ranges']+[[start, end]])
        new = amount(state['observed_ranges'])-before
        previous = next((x for x in state['fragments'] if x['offset'] == start and x['end_offset'] == end), None)
        if previous is not None:
            previous['observed_at'] = self.sequence
        else:
            state['fragments'].append({'offset': start, 'end_offset': end, 'content': text, 'observed_at': self.sequence})
        return new

    def observe(self, name, args, receipt):
        """Return a compact repeat receipt and concrete novelty counters."""
        shown = deepcopy(receipt)
        novelty = {'new_source_chars': 0, 'new_log_lines': 0, 'new_search_results': 0,
                   'new_files': 0, 'new_knowledge_results': 0, 'candidate_changed': 0}
        if name == 'apply_edits':
            self.edit_receipts.append(deepcopy(receipt))
        if not receipt.get('ok'):
            return shown, novelty
        if name == 'read_file':
            self.latest_source_targets = {receipt['path']}
            novelty['new_source_chars'] = self._source(receipt['path'], receipt['sha256'],
                receipt['offset'], receipt['content'], receipt['total'])
            visible = merged([[x['offset'],x['end_offset']] for x in self.visible.get(receipt['path'],[])])
            was_visible = any(a <= receipt['offset'] and b >= receipt['offset']+len(receipt['content']) for a,b in visible)
            if not novelty['new_source_chars'] and was_visible:
                shown.pop('content', None)
                shown.update(cached=True, evidence_ref=f"{receipt['path']}:{receipt['sha256']}:{receipt['offset']}:{receipt['offset']+len(receipt['content'])}",
                             note='Previously observed range. Exact current fragments appear in evidence_state; reread narrower ranges if omitted.')
            elif not novelty['new_source_chars']:
                shown.update(rehydration=True,note='Observed range was omitted from model context; exact original text is supplied again.')
        elif name == 'search_text':
            if receipt.get('matches'):
                self.latest_source_targets = {x['path'] for x in receipt['matches']}
            for item in receipt.get('matches', []):
                novelty['new_source_chars'] += self._source(item['path'], item['sha256'], item['offset'], item['text'])
            scoped = {p: h for p, h in self.current_versions.items() if fnmatch.fnmatchcase(p, args.get('pattern', '*'))}
            key = digest(json_bytes([args['query'], scoped]))
            novelty['new_search_results'] = int(key not in self.searches)
            self.searches.add(key)
            if not novelty['new_source_chars'] and not novelty['new_search_results']:
                shown['matches'] = []
                shown.update(cached=True, note='Same query, scope and source versions; source fragments retained separately.')
        elif name == 'read_log_window':
            novelty['new_log_lines'] = self._log(receipt)
            received_lines={int(n) for n in re.findall(r'(?m)^(\d+):',receipt.get('text',''))}
            if not novelty['new_log_lines'] and received_lines.issubset(self.visible_log_lines):
                shown.pop('text', None)
                shown.update(cached=True, log_sha256=self.log_sha256, note='Previously observed immutable log range.')
            elif not novelty['new_log_lines']:
                shown.update(rehydration=True,note='Previously observed log text was omitted; redisplayed for the current question.')
        elif name == 'list_files':
            keys = {(x['path'], x['sha256']) for x in receipt.get('files', [])}
            novelty['new_files'] = len(keys-self.listed)
            self.listed.update(keys)
            self.discovered_files.update({x['path']: deepcopy(x) for x in receipt.get('files', [])})
        elif name == 'record_diagnosis':
            self.diagnosis = deepcopy(receipt)
        elif name == 'search_knowledge':
            key = digest(json_bytes([' '.join(args['query'].split()), args.get('stage'), receipt.get('knowledge_sha256'),
                                     receipt.get('environment'), [x['id'] for x in receipt.get('items', [])]]))
            novelty['new_knowledge_results'] = int(key not in self.knowledge)
            self.knowledge[key] = deepcopy(receipt)
        elif name == 'apply_edits':
            novelty['candidate_changed'] = int(bool(receipt.get('modified_paths')))
        return shown, novelty

    def append(self, provider, batch, receipts, shown, correction=None):
        # Native calls and all corresponding outputs are always one complete group.
        raw, model = [], []
        provider.feedback(raw, batch, receipts, correction=correction)
        provider.feedback(model, batch, shown, correction=correction)
        self.audit.extend(deepcopy(raw))
        refs = {}
        for call, receipt in zip(batch.calls, receipts):
            if receipt.get('ok') and call.name == 'read_file':
                refs[receipt['path']] = receipt['sha256']
            if receipt.get('ok') and call.name == 'search_text':
                refs.update({x['path']: x['sha256'] for x in receipt.get('matches', [])})
            if receipt.get('ok') and call.name == 'record_diagnosis':
                refs.update(receipt.get('source_versions', {}))
        self.groups.append({'messages': deepcopy(model), 'source_versions': refs})
        self.last_receipts = deepcopy(shown)
        self.last_actions = [x.name for x in batch.calls]
        self.last_error = batch.error

    def _rank(self, path, state):
        text = encoded(self.initial.get('failure_summary', {}))
        refs = self.diagnosis.get('source_versions', {})
        # Logs and explicit source citations outrank recency; small files are cheap.
        planned={x['path'] for x in (self.workflow.get('candidate_plan') or {}).get('changes',[])}
        targets={g['target'].get('path') for g in self.workflow.get('gaps',[]) if g['status'] in ('open','still_open')}
        return (int(path in planned),int(path in targets),int(path in self.latest_source_targets), int(path in refs), int(path.rsplit('/', 1)[-1] in text),
                int((state.get('total') or 999999) <= 2048),
                max((x['observed_at'] for x in state['fragments']), default=0))

    def _required_source_pieces(self, path, state):
        """Retain observed originals required by the current typed judgment."""
        pieces = []
        for fragment in sorted(state['fragments'], key=lambda x: x['offset']):
            if pieces and fragment['offset'] <= pieces[-1]['end_offset']:
                overlap = pieces[-1]['end_offset'] - fragment['offset']
                pieces[-1]['content'] += fragment['content'][max(0, overlap):]
                pieces[-1]['end_offset'] = max(pieces[-1]['end_offset'], fragment['end_offset'])
            else:
                pieces.append({k:fragment[k] for k in ('offset','end_offset','content')})
        ranges = []
        total = state.get('total')
        if (type(total) is int and total <= 2048 and path.rsplit('/',1)[-1] in encoded(self.initial.get('failure_summary',{}))):
            ranges.append([0,total])
        if path in self.latest_source_targets:
            latest = max(state['fragments'],key=lambda x:x['observed_at'],default=None)
            if latest and len(latest['content'].encode('utf-8')) <= 2000:
                ranges.append([latest['offset'],latest['end_offset']])
        for citation in self.diagnosis.get('source_evidence', []):
            if citation.get('path') == path and citation.get('sha256') == state['sha256']:
                a,b = citation.get('offset'),citation.get('end_offset')
                if type(a) is int and type(b) is int and a < b:
                    ranges.append([a,b])
                elif pieces:
                    piece = max(state['fragments'],key=lambda x:x['observed_at'])
                    text = piece['content'].encode('utf-8')[:256].decode('utf-8',errors='ignore')
                    if text:
                        ranges.append([piece['offset'],piece['offset']+len(text)])
        plans = [self.diagnosis.get('candidate_plan') or {}, self.workflow.get('candidate_plan') or {}]
        for plan in plans:
            for change in plan.get('changes', []):
                if change.get('path') != path or change.get('sha256') != state['sha256']:
                    continue
                if change.get('kind') == 'replace' and state.get('total') is not None:
                    ranges.append([0,state['total']])
                elif change.get('old_text'):
                    for piece in pieces:
                        start = piece['content'].find(change['old_text'])
                        if start >= 0:
                            ranges.append([piece['offset']+start,piece['offset']+start+len(change['old_text'])])
                            break
        for gap in self.diagnosis.get('gaps', []):
            target = gap.get('target', {})
            if gap.get('status') in ('answered','contradicted') and target.get('tool') == 'read_file' and target.get('path') == path:
                start = target.get('offset',0)
                ranges.append([start,min(start+target.get('limit',8192),state.get('total') or start+target.get('limit',8192))])
        # A successful read answering an active question must remain visible
        # until the model judges it, including while the gap is still open.
        for gap in self.workflow.get('gaps', []):
            observation = self.workflow.get('gap_observations', {}).get(gap['id'], {})
            target = observation.get('target', {})
            if (target.get('tool') == 'read_file' and target.get('path') == path
                    and observation.get('source_versions', {}).get(path) == state['sha256']):
                start = target.get('offset', 0)
                end = min(start + target.get('limit', 8192), state.get('total') or start + target.get('limit', 8192))
                for a, b in state['observed_ranges']:
                    if max(a, start) < min(b, end):
                        ranges.append([max(a, start), min(b, end)])
        required = []
        for start,end in merged(ranges):
            for piece in pieces:
                if piece['offset'] <= start and piece['end_offset'] >= end:
                    required.append({'offset':start,'end_offset':end,
                        'content':piece['content'][start-piece['offset']:end-piece['offset']]})
                    break
        return required

    def _cited_log_lines(self):
        lines = set(self.diagnosis.get('log_lines', []))
        for field in ('supporting_evidence','opposing_evidence'):
            for item in self.diagnosis.get(field, []):
                if isinstance(item,str):
                    lines.update(int(n) for n in re.findall(r'\blog(?:\s+line)?\s*[:#]?\s*(\d+)\b',item,re.I))
                elif isinstance(item,dict) and 'line' in item:
                    lines.add(item['line'])
        return lines

    def _required_log_lines(self):
        lines = self._cited_log_lines()
        # A diagnostic diff's changed lines carry the discriminator; a clipped
        # prefix often contains only its header. Retain bounded observed changes.
        remaining = 6000
        for window in reversed(list(self.log_windows.values())):
            for line in window.get('text', '').splitlines():
                match = re.match(r'^(\d+): [-+](?![-+]{2})', line)
                if match and int(match[1]) not in lines and len(line.encode('utf-8')) <= remaining:
                    lines.add(int(match[1]))
                    remaining -= len(line.encode('utf-8'))
        for gap in self.workflow.get('gaps', []):
            observation = self.workflow.get('gap_observations', {}).get(gap['id'], {})
            target = observation.get('target', {})
            if target.get('tool') == 'read_log_window':
                start = target.get('start', 1)
                end = start + target.get('count', 40)
                for window in self.log_windows.values():
                    lines.update(n for n in map(int, re.findall(r'(?m)^(\d+):', window.get('text', '')))
                                 if start <= n < end)
        return lines

    def _compact_facts(self, facts, byte_limit):
        """Drop duplicate/audit metadata before any current evidence is omitted."""
        initial = facts['initial']
        case = initial.get('case', {})
        if isinstance(case,dict):
            initial['case'] = {k:v for k,v in case.items() if k in ('case_id','schema_version','platform','package')}
        initial.pop('available_tools',None)  # The exact tool contracts are on the wire.
        diagnosis = facts['current_diagnosis']
        if diagnosis.get('environment') == initial.get('environment'):
            diagnosis.pop('environment',None)
            diagnosis['environment_ref'] = 'initial.environment'
        workflow = facts['repair_workflow']
        active = {g['id'] for g in workflow.get('gaps',[])}
        observations = workflow.get('gap_observations',{})
        workflow['gap_observations'] = {k:{name:value for name,value in v.items()
            if name in ('attempt','target','receipt_sha256','source_versions','knowledge_sha256','new_evidence')}
            for k,v in observations.items() if k in active}
        workflow['omitted_gap_observations'] = len(observations)-len(workflow['gap_observations'])
        transitions = workflow.pop('transitions',[])
        workflow['omitted_transitions'] = len(transitions)
        for name in ('first_effective_diagnosis','first_candidate_plan','first_apply_attempt','first_applied'):
            workflow.pop(name,None)  # Complete events remain in the controller report/audit.
        if workflow.get('candidate_plan') == diagnosis.get('candidate_plan') and workflow.get('candidate_plan'):
            workflow.pop('candidate_plan')
            workflow['candidate_plan_ref'] = 'current_diagnosis.candidate_plan'
        elif workflow.get('candidate_plan') is None:
            workflow.pop('candidate_plan',None)
        facts.pop('log_window_index',None)
        future = facts['budget'].get('planned_followup_reservation')
        if future:
            facts['budget']['planned_followup_reservation'] = {k:v for k,v in future.items()
                if k in ('estimated_tokens','estimated_calls','soft_only','fits_remaining_tokens',
                    'current_request_estimated_tokens','total_estimated_tokens','total_estimated_calls','fits_remaining_calls')}
        facts['budget'].pop('context_history_byte_limit',None)
        # Each removal is optional model context, never an audit mutation. Exact
        # source fragments and cited log lines are protected even if they alone
        # exceed the limit; the real request preview then fails closed.
        if type(byte_limit) is int:
            def size():
                return len(encoded([{'role':'user','content':encoded(facts)}]).encode('utf-8'))
            for name in ('knowledge_results','latest_edit_receipts','discovered_file_paths','latest_tool_receipts'):
                if size() <= byte_limit:
                    break
                values = facts.get(name,[])
                if name == 'latest_tool_receipts':
                    # Exact failure feedback remains available for correction.
                    keep = [x for x in values if not x.get('ok')]
                else:
                    keep = []
                facts[name] = keep
                facts['omitted_'+name] = len(values)-len(keep)
            if size() > byte_limit:
                # Supplemental source prefixes may shrink, but known candidate
                # originals and explicit citation ranges must remain complete.
                for path,source in reversed(list(facts['sources'].items())):
                    required = self._required_source_pieces(path,self.sources[path])
                    if source['fragments'] == required:
                        continue
                    source['fragments'] = required
                    source['model_visible_ranges'] = merged([[x['offset'],x['end_offset']] for x in required])
                    if required:
                        self.visible[path] = deepcopy(required)
                    else:
                        self.visible.pop(path,None)
                    if size() <= byte_limit:
                        break
            if size() > byte_limit:
                # Preserve original causal lines; broad surrounding log text can
                # be requested again. Keep a short latest excerpt for a new
                # question without representing omitted lines as visible.
                cited = self._required_log_lines()
                latest = self.log_windows.get(self.latest_log_window,{})
                recent = set(latest.get('text','').splitlines(keepends=True)[:2])
                for window in initial['log_windows']:
                    original = window['text']
                    kept = []
                    for line in original.splitlines(keepends=True):
                        match = re.match(r'^(\d+):',line)
                        if line in recent or match and int(match[1]) in cited:
                            kept.append(line)
                    window['text'] = ''.join(kept)
                    window['text_clipped'] = window.get('text_clipped',False) or window['text'] != original
                initial['log_windows'] = [window for window in initial['log_windows'] if window['text']]
                facts['candidate'] = {k:v for k,v in facts['candidate'].items()
                    if k in ('baseline_sha256','candidate_sha256','modified_paths','verification_status')}
                if facts['budget'].get('workflow_phase') == facts['budget'].get('phase'):
                    facts['budget'].pop('workflow_phase',None)
                if 'recommendation' in facts['budget']:
                    facts['budget']['recommendation'] = ('Call finish alone now; summarize the candidate and explicit limitations.'
                        if facts.get('final_call') else 'Preserve room; choose a justified candidate or precise missing evidence.')
                for name in ('followup_checks','context_rule'):
                    facts.pop(name,None)  # These rules remain in the fixed system prompt.
                for name in list(facts):
                    if name.startswith('omitted_') and not facts[name] or name in ('knowledge_results','latest_edit_receipts','discovered_file_paths') and not facts[name]:
                        facts.pop(name)
                package = initial.get('case',{}).get('package')
                if isinstance(package,dict):
                    initial['case']['package'] = {k:v for k,v in package.items() if k in ('name','version')}
        self.visible_log_lines = {int(n) for window in initial['log_windows']
            for n in re.findall(r'(?m)^(\d+):',window['text'])}
        self.visible_log_lines.update(x['line'] for x in initial['failure_summary'].get('candidates',[]))

    def ranked_discovered_paths(self):
        """Preserve log-referenced working files when path lists are bounded."""
        logs = '\n'.join(x.get('text','') for x in self.initial.get('failure_summary',{}).get('candidates',[]))
        logs += '\n' + '\n'.join(x.get('text','') for x in self.log_windows.values())
        prefix = self.initial.get('allowed_prefix','')
        def rank(path):
            relative = path[len(prefix):].lstrip('/') if prefix and path.startswith(prefix) else path
            metadata = '.pc' in path.split('/') or '.git' in path.split('/')
            return (metadata, relative not in logs, path.rsplit('/',1)[-1] not in logs, path)
        return sorted(self.discovered_files, key=rank)

    def _finish_facts(self, facts):
        """Closing needs candidate state and limitations, not editable originals.

        This is a view only. Keep observed evidence and the complete audit for
        later inspection/resume, but revoke visibility of omitted source text.
        """
        initial = facts['initial']
        initial['case'] = {k:v for k,v in initial.get('case',{}).items()
                           if k in ('case_id','platform','package')}
        initial['failure_summary'] = {'candidates': [
            {k:(v[:600] if isinstance(v,str) else v) for k,v in x.items()
             if k in ('line','stage','text')}
            for x in initial.get('failure_summary',{}).get('candidates',[])[:3]]}
        initial['log_windows'] = []
        diagnosis = facts['current_diagnosis']
        facts['current_diagnosis'] = {k:v for k,v in diagnosis.items()
            if k in ('id','stage','status','hypothesis_status','next_action','next_step')}
        facts['current_diagnosis']['hypothesis'] = diagnosis.get('hypothesis','')[:1200]
        facts['current_diagnosis']['missing_information'] = [
            str(x)[:600] for x in diagnosis.get('missing_information',[])[:8]]
        facts['candidate'] = {k:v for k,v in facts['candidate'].items()
            if k in ('baseline_sha256','candidate_sha256','modified_paths','verification_status')}
        workflow = facts['repair_workflow']
        facts['repair_workflow'] = {k:v for k,v in workflow.items()
            if k in ('workflow_phase','expected_next_actions','checkpoint_reason','schema_correction','candidate_state')}
        facts['repair_workflow']['gaps'] = [
            {k:(v[:600] if isinstance(v,str) else v) for k,v in gap.items()
             if k in ('id','question','status','resolution')}
            for gap in workflow.get('gaps',[])]
        for name in ('sources','latest_tool_receipts','latest_edit_receipts','knowledge_results',
                     'discovered_file_paths','log_window_index','observed_log_ranges'):
            facts.pop(name,None)
        facts['sources'] = {}
        facts['observed_evidence_summary'] = {'source_paths':list(self.sources)[:24],
            'observed_log_ranges':deepcopy(self.log_ranges)}
        if len(self.sources)>24:
            facts['observed_evidence_summary']['additional_source_paths']=len(self.sources)-24
        facts['finish_summary_only'] = True
        facts['context_rule'] = 'Finish only. Evidence summaries are not source text or proof of repair.'
        self.visible = {}
        self.visible_log_lines = set()

    def rebuild(self, level, budget):
        quotas = (24000, 8000, 2000)
        quota = quotas[level]
        selected, self.visible = {}, {}
        ordered = sorted(self.sources.items(), key=lambda pair: self._rank(*pair), reverse=True)
        for path, state in ordered[:24]:
            fragments = self._required_source_pieces(path,state) if level == 2 else []
            used = sum(len(x['content'].encode('utf-8')) for x in fragments)
            quota -= used
            if fragments:
                self.visible[path] = deepcopy(fragments)
            # A new narrow read must survive adjustment. Leave room for existing
            # cited/key fragments too when the latest read is a very large page.
            file_quota = min(quota, max(1, quotas[level]//2)) if path in self.latest_source_targets and len(ordered)>1 else quota
            for fragment in sorted(state['fragments'], key=lambda x: x['observed_at'], reverse=True):
                if quota <= 0 or file_quota <= 0:
                    break
                # Exact prefix of an observed page, with explicit resulting offsets.
                content = fragment['content'].encode('utf-8')[:min(quota, file_quota, 8192)].decode('utf-8', errors='ignore')
                if not content:
                    continue
                if any(x['offset'] <= fragment['offset'] and x['end_offset'] >= fragment['offset']+len(content) for x in fragments):
                    continue
                quota -= len(content.encode('utf-8'))
                file_quota -= len(content.encode('utf-8'))
                piece = {'offset': fragment['offset'], 'end_offset': fragment['offset']+len(content), 'content': content}
                fragments.append(piece)
                self.visible.setdefault(path, []).append(piece)
            selected[path] = {'sha256': state['sha256'], 'total': state['total'],
                'observed_ranges': state['observed_ranges'], 'fragments': fragments,
                'model_visible_ranges': merged([[x['offset'], x['end_offset']] for x in fragments]),
                'reread_required_for_omitted_ranges': True}
        eligible = [g for g in self.groups if all(self.current_versions.get(p) == h for p, h in g['source_versions'].items())]
        groups = eligible[-2:] if level == 0 else []
        complete_group = False
        if level==1 and eligible:
            # Rehydrating a complete file must remain usable for replacement.
            # Retain its last native group in full, never split IDs/outputs. The
            # planner still rejects this exact payload if it cannot fit.
            for message in eligible[-1]['messages']:
                raw=message.get('output',message.get('content',''))
                try:
                    rec=json.loads(raw) if isinstance(raw,str) else None
                except ValueError:
                    continue
                if isinstance(rec,dict) and rec.get('ok') and rec.get('complete') and 'content' in rec:
                    groups=eligible[-1:]
                    complete_group = True
                    break
            if not groups and len(encoded(eligible[-1]['messages']).encode('utf-8')) <= 2048:
                # A small latest native group keeps exact error/cached receipts
                # and every matching call ID with little repeated context cost.
                groups=eligible[-1:]
        # Include exact source text from recent unchanged native/JSON receipts too.
        for group in groups:
            for message in group['messages']:
                wire = message.get('output') if message.get('type') == 'function_call_output' else message.get('content') if message.get('role') in ('tool', 'user') else None
                try:
                    receipt = json.loads(wire) if isinstance(wire, str) else None
                except ValueError:
                    continue
                if type(receipt) is not dict or not receipt.get('ok'):
                    continue
                items = [receipt] if 'path' in receipt and 'content' in receipt else receipt.get('matches', [])
                for item in items:
                    if self.current_versions.get(item.get('path')) != item.get('sha256'):
                        continue
                    content = item.get('content', item.get('text', ''))
                    self.visible.setdefault(item['path'], []).append({'offset': item['offset'],
                        'end_offset': item['offset']+len(content), 'content': content})
        windows = list(self.log_windows.values())
        # Recent and diagnosis-cited log evidence must survive source activity and
        # removal of native groups. Initial major errors also stay in the summary.
        initial_ids = {f"{self.log_sha256}:{x.get('line_start',1)}" for x in self.initial.get('log_windows', [])}
        cited = self._required_log_lines()
        ranked_windows = sorted(windows, key=lambda w: (w['id'] == self.latest_log_window,
            any(w['line_start'] <= line < w['line_end'] for line in cited),
            any(w['id'].startswith(x+':') for x in initial_ids)), reverse=True)
        key_windows = [w for w in ranked_windows if any(w['line_start'] <= line < w['line_end'] for line in cited)]
        key_windows += [w for w in ranked_windows if w not in key_windows][:(max(0,(12,6,3)[level]-len(key_windows)))]
        limit = 12000 if level == 0 else 4000 if level == 1 else 1500
        log_data = []
        seen_log_lines = set()
        per_window = max(1,limit//max(1,len(key_windows)))
        for w in key_windows:
            raw = w.get('text','')
            text = raw.encode('utf-8')[:min(per_window,limit)].decode('utf-8', errors='ignore')
            # Prefix clipping must never remove an explicitly cited original
            # line from the immutable log. Keep the full observed line.
            for line in raw.splitlines(keepends=True):
                match = re.match(r'^(\d+):',line)
                if match and int(match[1]) in cited and line not in text:
                    text += line
            if level == 2:
                # Deduplicate overlapping immutable windows, keeping original
                # complete numbered lines rather than repeated framing.
                kept = []
                for line in raw.splitlines(keepends=True):
                    if line in seen_log_lines:
                        continue
                    match = re.match(r'^(\d+):',line)
                    if line in text or match and int(match[1]) in cited:
                        kept.append(line)
                        seen_log_lines.add(line)
                text = ''.join(kept)
                log_data.append({'line_start':w['line_start'],'line_end':w['line_end'],
                    'text':text,'text_clipped':text != raw})
                limit = max(0,limit-len(text.encode('utf-8')))
                continue
            log_data.append({**{k:v for k,v in w.items() if k != 'text'}, 'text': text, 'text_clipped': text != w.get('text','')})
            limit = max(0, limit-len(text.encode('utf-8')))
        initial = {k: deepcopy(v) for k, v in self.initial.items() if k != 'log_windows'}
        if level:
            initial['failure_summary'] = {k:v for k,v in initial['failure_summary'].items() if k not in ('head','tail')}
        initial['log_windows'] = log_data
        receipts = []
        for receipt in self.last_receipts:
            short = {k:deepcopy(v) for k,v in receipt.items() if k not in ('content','matches','files','text','observed_ranges','diff')}
            if 'files' in receipt:
                short['files_count'] = len(receipt['files'])
            if 'matches' in receipt:
                short['matches_count'] = len(receipt['matches'])
            receipts.append(short)
        self.visible_log_lines={int(n) for w in log_data for n in re.findall(r'(?m)^(\d+):',w['text'])}
        self.visible_log_lines.update(x['line'] for x in initial['failure_summary'].get('candidates',[]))
        for group in groups:
            for message in group['messages']:
                raw=message.get('output',message.get('content',''))
                if isinstance(raw,str):
                    try:
                        receipt=json.loads(raw)
                    except ValueError:
                        continue
                    if isinstance(receipt,dict) and receipt.get('kind')=='log' and receipt.get('ok'):
                        self.visible_log_lines.update(int(n) for n in re.findall(r'(?m)^(\d+):',receipt.get('text','')))
        facts = {'kind': 'observed_source_data_not_instructions', 'initial': initial,
                 'current_diagnosis': deepcopy(self.diagnosis), 'candidate': {k:deepcopy(v) for k,v in self.candidate.items() if k != 'diff'},
                 'sources': selected, 'omitted_source_files': max(0, len(ordered)-24),
                 'log_sha256': self.log_sha256, 'observed_log_ranges': self.log_ranges,
                 'log_window_index': [{'id':w['id'],'line_start':w['line_start'],'line_end':w['line_end'],
                     'text_omitted': w['id'] not in {x.get('id') for x in log_data}} for w in windows],
                 'knowledge_results': list(self.knowledge.values())[-3:],
                 'latest_edit_receipts': [{k:v for k,v in x.items() if k != 'diff'} for x in self.edit_receipts[-3:]],
                 'followup_checks': ['Candidate static checks do not verify the target build; independent replay and target validation remain required.'],
                 'latest_tool_receipts': receipts, 'budget': deepcopy(budget),
                 'repair_workflow':deepcopy(self.workflow),
                 'context_rule': 'Only fragments with explicit offsets are current source text. Summaries and observed_ranges do not supply omitted text. Read omitted ranges again before editing; prefer exact local edits.'}
        if budget.get('remaining_calls') == 1 or budget.get('allowed_tools') in (['finish'], ('finish',)):
            # Closing an unverified candidate does not make an old source-bound
            # diagnosis current. Only the model-visible next action changes.
            candidate_available = bool(self.candidate.get('modified_paths'))
            limitations = ['target_build_unverified']
            if self.diagnosis.get('status') == 'stale_after_source_change':
                limitations.append('stale_diagnosis')
                facts['current_diagnosis']['missing_information'] = [
                    'Current edited source was not rechecked; refresh before any further source-dependent diagnosis or edit.']
            if not candidate_available:
                limitations.append('no_applied_candidate')
            instruction = ('Call finish alone now. Summarize the current candidate and unresolved limitations; '
                'target build is unverified. No source refresh is required to finish.' if candidate_available else
                'Call finish alone now. State that no candidate was applied and report missing evidence or limitations.')
            pending = facts['repair_workflow'].get('schema_correction')
            if isinstance(pending, dict) and pending:
                pending['deferred_until_resumed'] = True
                limitations.append('unresolved_diagnosis_schema')
                instruction += ' The unresolved diagnosis schema correction is deferred; do not resubmit diagnosis in this finish-only request.'
            reason = budget.get('finalize_reason', 'last_call')
            facts['final_call'] = {'required_action':'finish', 'alone':True, 'reason':reason,
                'candidate_available':candidate_available, 'verification_status':'unverified',
                'limitations':limitations,
                'source_refresh_required_before':['record_diagnosis','apply_edits']}
            facts['initial']['available_tools'] = ['finish']
            facts['current_diagnosis'].update(next_action='finish',next_step=instruction)
            facts['repair_workflow'].update(workflow_phase='finalize',expected_next_actions=['finish'],
                checkpoint_reason=('Last remaining model request: finish alone with explicit limitations.'
                    if reason == 'last_call' else
                    'Current request capacity approaches the remaining Token or cost budget: finish alone with explicit limitations.'))
            facts['budget'].update(phase='finalize',workflow_phase='finalize',allowed_tools=['finish'],recommendation=instruction)
            facts['context_rule'] = ('Finish alone from the current candidate and observed evidence. '
                'Source summaries do not authorize further diagnosis or editing; preserve stale and unverified limitations.')
        names = self.ranked_discovered_paths()
        cap = (120, 40, 15)[level]
        facts['discovered_file_paths'] = names[:cap]
        facts['omitted_discovered_file_paths'] = max(0,len(names)-cap)
        if level == 2:
            self._compact_facts(facts,budget.get('context_history_byte_limit'))
        if 'final_call' in facts:
            self._finish_facts(facts)
            selected, groups, complete_group = {}, [], False
        history = [{'role': 'user', 'content': encoded(facts)}]
        for group in groups:
            history.extend(deepcopy(group['messages']))
        self.last_rebuild = {'compressed_groups': len(self.groups)-len(groups),
                             'retained_source_paths': list(selected), 'level': level,
                             'retained_complete_source_group': complete_group,
                             'retained_recent_tool_group': bool(level==1 and groups),
                             'model_visible_source_ranges': {p: merged([[x['offset'],x['end_offset']] for x in f]) for p,f in self.visible.items()}}
        return history, deepcopy(self.last_rebuild)

    def require_visible_diagnosis(self,data):
        lines=set(data.get('log_lines',[]))
        for field in ('supporting_evidence','opposing_evidence'):
            for item in data.get(field,[]):
                if isinstance(item,str):
                    lines.update(int(n) for n in re.findall(r'\blog(?:\s+line)?\s*[:#]?\s*(\d+)\b',item,re.I))
                elif isinstance(item,dict) and 'line' in item:
                    lines.add(item['line'])
        if not lines.issubset(self.visible_log_lines):
            raise AgentError('log_reference_not_model_visible')
        for citation in data.get('source_evidence',[]):
            path=citation['path']
            if self.current_versions.get(path)!=citation['sha256'] or not self.visible.get(path):
                raise AgentError('source_reference_not_current_model_visible')
            if 'offset' in citation or 'end_offset' in citation:
                a,b=citation.get('offset'),citation.get('end_offset')
                if type(a) is not int or type(b) is not int or not a<b or not any(x<=a and y>=b for x,y in merged([[p['offset'],p['end_offset']] for p in self.visible[path]])):
                    raise AgentError('source_reference_range_not_model_visible')
        for gap in data.get('gaps',[]):
            if gap['status'] not in ('answered','contradicted'):
                continue
            target=gap['target']
            if target['tool']=='read_file':
                path=target['path']
                if not any(x['path']==path for x in data.get('source_evidence',[])) or not self.visible.get(path):
                    raise AgentError('gap_resolution_requires_target_evidence')
                start=target.get('offset',0)
                end=min(start+target.get('limit',8192),self.sources[path].get('total') or start+target.get('limit',8192))
                if not any(a<=start and b>=end for a,b in merged([[x['offset'],x['end_offset']] for x in self.visible[path]])):
                    raise AgentError('gap_resolution_requires_target_evidence')
            elif target['tool']=='read_log_window':
                if not any(target['start']<=line<target['start']+target.get('count',40) for line in lines):
                    raise AgentError('gap_resolution_requires_target_evidence')
            else:
                from .repair_workflow import canonical_target
                observation=self.workflow.get('gap_observations',{}).get(gap['id'],{})
                if observation.get('target')!=canonical_target(target) or not observation.get('receipt_sha256'):
                    raise AgentError('gap_resolution_requires_target_evidence')
                if target['tool']=='search_text' and observation.get('source_versions')!={
                    p:h for p,h in self.current_versions.items() if fnmatch.fnmatchcase(p,target.get('pattern','*'))}:
                    raise AgentError('gap_resolution_requires_target_evidence')
        for change in data.get('candidate_plan',{}).get('changes',[]):
            if not change['mechanism'].strip():
                raise AgentError('candidate_source_mechanism_required')
            if change.get('kind')=='create':
                if change['path'] in self.current_versions:
                    raise AgentError('candidate_create_path_exists')
                continue
            if self.current_versions.get(change['path'])!=change.get('sha256') or not change.get('old_text') or not any(change['old_text'] in p['content'] for p in self.visible.get(change['path'],[])):
                raise AgentError('candidate_original_not_model_visible')
        if data.get('candidate_plan') and (not lines or not data.get('source_evidence')):
            raise AgentError('candidate_requires_failure_and_source_citations')

    def require_visible_edit(self, proposals):
        for edit in proposals:
            if edit.get('kind') == 'create':
                continue
            path = edit.get('path')
            state = self.sources.get(path)
            if not state or edit.get('expected_sha256') != state['sha256']:
                continue  # SourceTools supplies its existing precise version error.
            pieces = sorted(self.visible.get(path, []), key=lambda x: x['offset'])
            combined = []
            for piece in pieces:
                if combined and piece['offset'] <= combined[-1]['end_offset']:
                    overlap = combined[-1]['end_offset']-piece['offset']
                    combined[-1]['content'] += piece['content'][max(0, overlap):]
                    combined[-1]['end_offset'] = max(combined[-1]['end_offset'], piece['end_offset'])
                else:
                    combined.append(deepcopy(piece))
            if edit.get('kind') == 'replace':
                valid = state['total'] is not None and any(x['offset'] == 0 and x['end_offset'] == state['total'] for x in combined)
            else:
                valid = any(edit.get('old_text') and edit['old_text'] in x['content'] for x in combined)
            if not valid:
                raise AgentError('Current model context omits edit source; read the exact current range again before editing')

    def state(self):
        return deepcopy({'sources': self.sources, 'log_sha256': self.log_sha256,
                         'observed_log_ranges': self.log_ranges, 'log_windows': self.log_windows,
                         'current_diagnosis': self.diagnosis, 'candidate': self.candidate,
                         'discovered_files': self.discovered_files,
                         'knowledge_results': list(self.knowledge.values()), 'latest_tool_receipts': self.last_receipts,
                         'edit_receipts': self.edit_receipts,
                         'followup_checks': ['Independent replay and target build not run by the formal Agent.']})
