"""Rebuild model context from observed facts; never trim the complete audit.

Source ranges are character offsets, matching SourceTools. Model-visible source
is separately tracked: a coverage receipt is not a substitute for exact text.
"""
from __future__ import annotations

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
        # This checkpoint is based only on successful original read receipts.
        # The seeded diagnosis already has an ID; it is not a model judgment.
        self.initial_source_path = None
        self.initial_source_receipts = []
        self.initial_diagnosis_accepted = False
        self.accepted_candidate_unresolved = []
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
        self.initial_source_receipts = [proof for proof in self.initial_source_receipts
            if versions.get(proof['receipt']['path']) == proof['receipt']['sha256']]
        refs = self.diagnosis.get('source_versions', {})
        if any(versions.get(p) != h for p, h in refs.items()):
            missing = deepcopy(self.diagnosis.get('missing_information',[]))
            refresh = 'Read current edited source before further source-dependent decisions.'
            if refresh not in missing:
                missing.append(refresh)
            self.diagnosis = {'stage': self.diagnosis.get('stage', 'unknown'),
                'status': 'stale_after_source_change', 'hypothesis': 'Previous source-dependent hypothesis requires rechecking.',
                'supporting_evidence': [], 'opposing_evidence': [],
                'missing_information': missing,
                'next_step': 'Read affected current source.', 'source_versions': {}}
            if self.accepted_candidate_unresolved:
                self.diagnosis['accepted_candidate_unresolved'] = deepcopy(self.accepted_candidate_unresolved)

    def accept_candidate_limits(self, record, *, preserve_legacy=False):
        """Keep exact limitations from a validated, accepted model judgment.

        Called only after successful diagnosis acceptance or a committed edit.
        These independent questions are summary state, never current evidence or
        a replayable candidate plan. A new accepted judgment replaces them.
        """
        if not preserve_legacy:
            self.accepted_candidate_unresolved = deepcopy((record.get('candidate_plan') or {}).get('unresolved', []))
        self.initial_diagnosis_accepted = True
        self.initial_source_receipts = []
        self.diagnosis.pop('accepted_candidate_unresolved',None)
        if self.accepted_candidate_unresolved and not record.get('candidate_plan'):
            self.diagnosis['accepted_candidate_unresolved'] = deepcopy(self.accepted_candidate_unresolved)

    def _remember_initial_source(self, receipt):
        if self.initial_diagnosis_accepted or self.workflow.get('active_hypothesis_id'):
            return
        path = receipt['path']
        if self.initial_source_path is None:
            self.initial_source_path = path
        if path != self.initial_source_path or self.current_versions.get(path) != receipt['sha256']:
            return
        proof = {'receipt':deepcopy(receipt), 'receipt_sha256':digest(json_bytes(receipt))}
        if not any(item['receipt_sha256'] == proof['receipt_sha256'] for item in self.initial_source_receipts):
            self.initial_source_receipts.append(proof)

    def _initial_source_ranges(self, path, state, pieces):
        """Protect actual checkpoint originals; metadata cannot recreate text."""
        if (self.initial_diagnosis_accepted or self.workflow.get('active_hypothesis_id')
                or self.diagnosis.get('status') == 'stale_after_source_change'
                or path != self.initial_source_path or self.current_versions.get(path) != state['sha256']):
            return []
        ranges = []
        for proof in self.initial_source_receipts:
            receipt = proof['receipt']
            if (proof['receipt_sha256'] != digest(json_bytes(receipt)) or not receipt.get('ok')
                    or receipt['path'] != path or receipt['sha256'] != state['sha256']):
                continue
            start, text = receipt['offset'], receipt['content']
            end = start+len(text)
            for piece in pieces:
                a,b = max(start,piece['offset']),min(end,piece['end_offset'])
                if a < b and piece['content'][a-piece['offset']:b-piece['offset']] == text[a-start:b-start]:
                    ranges.append([a,b])
        return ranges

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
            self._remember_initial_source(receipt)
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
            from .source_tools import search_paths
            scoped = {p: self.current_versions[p] for p in search_paths(self.current_versions, args.get('pattern', '*'))}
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
            self.accept_candidate_limits(receipt)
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
        batch_targets = set()
        for call, receipt in zip(batch.calls, receipts):
            if receipt.get('ok') and call.name == 'read_file':
                refs[receipt['path']] = receipt['sha256']
                batch_targets.add(receipt['path'])
            if receipt.get('ok') and call.name == 'search_text':
                refs.update({x['path']: x['sha256'] for x in receipt.get('matches', [])})
                batch_targets.update(x['path'] for x in receipt.get('matches', []))
            if receipt.get('ok') and call.name == 'record_diagnosis':
                refs.update(receipt.get('source_versions', {}))
        self.groups.append({'messages': deepcopy(model), 'source_versions': refs})
        if batch_targets:
            self.latest_source_targets = batch_targets
        # Compact views can omit native call/output pairs. Keep each receipt's
        # actual tool owner so a later diagnosis refusal is not an edit failure.
        self.last_receipts = [{**deepcopy(receipt), 'tool':call.name}
            for call,receipt in zip(batch.calls,shown)]
        self.last_actions = [x.name for x in batch.calls]
        self.last_error = batch.error

    @staticmethod
    def _path_mention(path, text):
        """Match observed path suffixes, never package names or guessed locations."""
        parts = path.split('/')
        for length in range(len(parts), 0, -1):
            suffix = '/'.join(parts[-length:])
            if re.search(r'(?<![\w.-])' + re.escape(suffix) + r'(?![\w./-])', text):
                # An archived copy sharing a basename is not the live reference.
                if '.pc' in parts and '.pc' not in parts[-length:]:
                    continue
                return length
        return 0

    def _failure_evidence_text(self):
        return encoded(self.initial.get('failure_summary', {})) + '\n' + '\n'.join(
            window.get('text', '') for window in self.log_windows.values())

    def _path_rank(self, path, text=None):
        if text is None:
            text = self._failure_evidence_text()
        plans = [self.diagnosis.get('candidate_plan') or {}, self.workflow.get('candidate_plan') or {}]
        planned = {change['path'] for plan in plans for change in plan.get('changes', [])}
        gaps = self.diagnosis.get('gaps', []) + self.workflow.get('gaps', [])
        targets = {gap.get('target', {}).get('path') for gap in gaps
                   if gap.get('status') in ('open', 'still_open')}
        refs = set(self.diagnosis.get('source_versions', {})) | {
            item.get('path') for item in self.diagnosis.get('source_evidence', [])}
        mention = self._path_mention(path, text)
        direct = any(source_path != path and self.current_versions.get(source_path) == state['sha256']
            and any(self._path_mention(path, piece['content']) >= 2 for piece in state['fragments'])
            for source_path, state in self.sources.items())
        return (int(path in planned), int(path in targets), int(path in refs),
                int(direct), int(path in self.latest_source_targets), int(bool(mention)),
                int('.pc' not in path.split('/')), mention)

    def ranked_discovered_paths(self):
        """Order actual discovered paths for compression and first source hints."""
        # The lexical tie break makes receipt order irrelevant.
        text = self._failure_evidence_text()
        return sorted(sorted(self.discovered_files), key=lambda path: self._path_rank(path, text), reverse=True)

    def _relevant_discovered_paths(self):
        text = self._failure_evidence_text()
        ranks = {path: self._path_rank(path, text) for path in sorted(self.discovered_files)}
        return [path for path in sorted(ranks, key=ranks.get, reverse=True) if any(ranks[path][:6])]

    def _rank(self, path, state):
        # Logs and accepted typed references outrank supplemental source recency.
        return (*self._path_rank(path),
                int((state.get('total') or 999999) <= 2048),
                max((x['observed_at'] for x in state['fragments']), default=0))

    @staticmethod
    def _observed_pieces(state):
        pieces = []
        for fragment in sorted(state['fragments'], key=lambda x: x['offset']):
            if pieces and fragment['offset'] <= pieces[-1]['end_offset']:
                overlap = pieces[-1]['end_offset'] - fragment['offset']
                pieces[-1]['content'] += fragment['content'][max(0, overlap):]
                pieces[-1]['end_offset'] = max(pieces[-1]['end_offset'], fragment['end_offset'])
            else:
                pieces.append({k:fragment[k] for k in ('offset','end_offset','content')})
        return pieces

    def _failure_source_ranges(self, path, state):
        """Keep bounded originals around source lines named in the real log.

        Line numbers are usable only in an observed prefix starting at zero.
        A log reference beyond that prefix never manufactures source text.
        """
        if '.pc' in path.split('/') and not self._path_mention(path, self._failure_evidence_text()):
            return []
        prefix = next((piece for piece in self._observed_pieces(state) if piece['offset'] == 0), None)
        if not prefix:
            return []
        parts = path.split('/')
        aliases = '|'.join(re.escape('/'.join(parts[-length:])) for length in range(len(parts),0,-1))
        text = self._failure_evidence_text()
        referenced = {int(line) for line in re.findall(
            r'(?<![\w.-])(?:' + aliases + r'):(\d+)(?::\d+)?\b', text)}
        referenced.update(int(line) for line in re.findall(
            r'File\s+[\"\'](?:[^\"\']*/)?(?:' + aliases + r')[\"\'],\s*line\s+(\d+)', text))
        # Compiler/traceback locations use physical source lines. Unicode line
        # separators inside a comment/string must not shift those line numbers.
        lines = re.findall(r'[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$',prefix['content'])
        offsets = [0]
        for line in lines:
            offsets.append(offsets[-1]+len(line))
        ranges = []
        for number in sorted(referenced):
            if not 1 <= number <= len(lines):
                continue
            start, end = offsets[max(0,number-4)], offsets[min(len(lines),number+3)]
            if end-start > 2048:
                start = max(start,offsets[number-1]-512)
                end = min(end,start+2048)
            ranges.append([start,end])
        return ranges

    def _deduplicate_group_sources(self, selected, groups):
        ranges = {}
        for group in groups:
            for message in group['messages']:
                raw = message.get('output') if message.get('type') == 'function_call_output' else message.get('content') if message.get('role') in ('tool', 'user') else None
                try:
                    receipt = json.loads(raw) if isinstance(raw, str) else None
                except ValueError:
                    continue
                if not isinstance(receipt, dict) or not receipt.get('ok'):
                    continue
                items = [receipt] if 'path' in receipt and 'content' in receipt else receipt.get('matches', [])
                for item in items:
                    if self.current_versions.get(item.get('path')) != item.get('sha256'):
                        continue
                    content = item.get('content', item.get('text', ''))
                    ranges.setdefault(item['path'], []).append([item['offset'], item['offset'] + len(content)])
        for path, source in selected.items():
            pieces = []
            for piece in source['fragments']:
                remaining = [[piece['offset'], piece['end_offset']]]
                for start, end in merged(ranges.get(path, [])):
                    remaining = [[a, min(b, start)] for a,b in remaining if a < start] + [
                        [max(a, end), b] for a,b in remaining if b > end]
                pieces.extend({'offset': a, 'end_offset': b,
                    'content': piece['content'][a-piece['offset']:b-piece['offset']]} for a,b in sorted(remaining))
            source['fragments'] = pieces
            source['model_visible_ranges'] = merged([[x['offset'], x['end_offset']] for x in pieces])
            if pieces:
                self.visible[path] = deepcopy(pieces)
            else:
                self.visible.pop(path, None)

    def _required_source_pieces(self, path, state):
        """Retain observed originals required by the current typed judgment."""
        pieces = self._observed_pieces(state)
        ranges = self._failure_source_ranges(path,state) + self._initial_source_ranges(path,state,pieces)
        total = state.get('total')
        if (type(total) is int and total <= 2048 and self._path_mention(path, self._failure_evidence_text())):
            ranges.append([0,total])
        if path in self.latest_source_targets:
            latest = max(state['fragments'],key=lambda x:x['observed_at'],default=None)
            # A cached complete reread omitted its native text because the prior
            # request already exposed it. The next compact view must still
            # supply that original; unrelated newly read large pages stay optional.
            complete = (latest and latest['offset'] == 0 and latest['end_offset'] == total
                and any(receipt.get('path') == path and receipt.get('complete') and receipt.get('cached')
                        for receipt in self.last_receipts))
            if latest and (complete or len(latest['content'].encode('utf-8')) <= 2000):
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
        # A discriminator's actual original is needed before the model can
        # answer it. Keep only privately accepted, current exact observations;
        # a target, cached host body or receipt metadata alone supplies no text.
        if (self.diagnosis.get('id') == self.workflow.get('active_hypothesis_id')
                and self.diagnosis.get('status') != 'stale_after_source_change'
                and self.current_versions.get(path) == state['sha256']):
            from .repair_workflow import canonical_target
            for gap in self.workflow.get('gaps', []):
                target = gap.get('target', {})
                observation = self.workflow.get('gap_observations', {}).get(gap['id'], {})
                receipt_hash = observation.get('receipt_sha256')
                versions = observation.get('source_versions', {})
                if (gap.get('status') not in ('open','still_open') or target.get('tool') != 'read_file'
                        or target.get('path') != path or observation.get('tool') != 'read_file'
                        or observation.get('path') != path or observation.get('target') != canonical_target(target)
                        or observation.get('sha256') != state['sha256']
                        or not isinstance(receipt_hash,str) or len(receipt_hash) != 64
                        or any(char not in '0123456789abcdef' for char in receipt_hash)
                        or not isinstance(versions,dict)
                        or any(self.current_versions.get(p) != version for p,version in versions.items())):
                    continue
                start = target.get('offset',0)
                end = min(start+target.get('limit',8192),total) if type(total) is int else start+target.get('limit',8192)
                # Intersect the request with observed characters. Missing pages
                # cannot become visible merely because the target was recorded.
                ranges.extend([max(start,piece['offset']),min(end,piece['end_offset'])]
                    for piece in pieces if max(start,piece['offset']) < min(end,piece['end_offset']))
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
        correction=self.workflow.get('diagnosis_correction',{})
        if correction.get('action')=='record_diagnosis':
            # These numbered originals passed visibility before a source-only
            # refusal. Retain the actual log body without accepting that judgment.
            observed={int(n) for window in self.log_windows.values()
                for n in re.findall(r'(?m)^(\d+):',window.get('text',''))}
            lines.update(number for number in correction.get('required_log_lines',[])[:100]
                if type(number) is int and number in observed)
        return lines

    def _essential_log_lines(self):
        """Retain observed causal chains across windows, independent of recency."""
        cited = self._cited_log_lines()
        paths = self._relevant_discovered_paths()
        required = set()
        for window in self.log_windows.values():
            lines = window.get('text', '').splitlines(keepends=True)
            for index, line in enumerate(lines):
                match = re.match(r'^(\d+):', line)
                explicit = match and int(match[1]) in cited
                causal = bool(re.search(r'\b(error|fatal|failed|failure|undefined reference|cannot|not found)\b', line, re.I))
                reference = (bool(re.search(r'\b(warning|mismatch|unsupported|unrecognized|invalid)\b', line, re.I))
                    and any(self._path_mention(path, line) for path in paths))
                body = re.sub(r'^\d+:\s*', '', line)
                difference = bool(re.match(r'(?:[+-](?![+-])(?=.*[^+\-\s])|---\s+\S|\+\+\+\s+\S|@@)', body))
                detail = difference or bool(re.match(r'(?:#\s*include\b|In file included from\b|from .+:\d+)', body, re.I))
                if explicit or causal or reference or detail:
                    # Compiler origin/include rows and diff headers often sit
                    # immediately before the stopping error. Only observed
                    # neighbouring originals are retained, with their numbers.
                    span = 2 if detail or re.search(r'\b(fatal|undefined reference)\b', line, re.I) else 0
                    required.update(lines[max(0,index-span):index+span+1])
        latest = self.log_windows.get(self.latest_log_window, {}).get('text', '').splitlines(keepends=True)
        if not any(line in required for line in latest):
            required.update(latest[:2])
        return required

    def _accepted_diagnosis_group(self, group):
        calls = [message for message in group['messages']
                 if message.get('type') == 'function_call' or message.get('tool_calls')]
        outputs = [message for message in group['messages']
                   if message.get('type') == 'function_call_output' or message.get('role') == 'tool']
        if len(calls) != 1 or len(outputs) != 1 or not self.diagnosis.get('id'):
            return False
        call = calls[0]
        name = call.get('name') if call.get('type') == 'function_call' else (
            call['tool_calls'][0].get('function', {}).get('name') if len(call['tool_calls']) == 1 else None)
        try:
            receipt = json.loads(outputs[0].get('output', outputs[0].get('content', '')))
        except (TypeError, ValueError):
            return False
        return (name == 'record_diagnosis' and isinstance(receipt, dict) and receipt.get('ok') is True
            and receipt.get('id') == self.diagnosis['id']
            and {k:v for k,v in receipt.items() if k != 'ok'} == {k:v for k,v in self.diagnosis.items() if k != 'ok'})

    @staticmethod
    def _canonical_facts(facts):
        """One public representation of accepted state; internal guards keep all fields."""
        diagnosis = facts['current_diagnosis']
        workflow = facts['repair_workflow']
        for field in ('gaps', 'candidate_plan'):
            if workflow.get(field) == diagnosis.get(field) and workflow.get(field):
                workflow.pop(field)
                workflow[field + '_ref'] = 'current_diagnosis.' + field
        for index, receipt in enumerate(facts['latest_tool_receipts']):
            if (receipt.get('ok') is True and diagnosis.get('id')
                    and receipt.get('id') == diagnosis['id']
                    and {k:v for k,v in receipt.items() if k not in ('ok','tool')} == {k:v for k,v in diagnosis.items() if k != 'ok'}):
                facts['latest_tool_receipts'][index] = {'ok': True, 'id': diagnosis['id'],
                    'tool':receipt.get('tool','record_diagnosis'), 'diagnosis_ref': 'current_diagnosis'}

    @staticmethod
    def _project_diagnosis_prose(diagnosis):
        """Bound public explanation only; typed evidence and internal judgment stay intact."""
        # Legacy unresolved limitations need not have a typed gap counterpart.
        # Retain that entire array rather than hiding its later independent items.
        limits = {'hypothesis':128, 'supporting_evidence':64, 'opposing_evidence':64, 'next_step':64}
        original = {key:deepcopy(diagnosis[key]) for key in limits if key in diagnosis}
        omitted = {}
        for key,value in original.items():
            limit = limits[key]
            if isinstance(value,str):
                excerpt = value.encode('utf-8')[:limit].decode('utf-8', errors='ignore')
                removed = len(value)-len(excerpt)
            elif isinstance(value,list) and all(isinstance(item,str) for item in value):
                excerpt = []
                room = limit
                for item in value:
                    if room <= 0:
                        break
                    piece = item.encode('utf-8')[:room].decode('utf-8', errors='ignore')
                    excerpt.append(piece)
                    room -= len(piece.encode('utf-8'))
                removed = sum(map(len,value))-sum(map(len,excerpt))
            else:
                continue
            if removed:
                diagnosis[key] = excerpt
                omitted[key] = removed
        if omitted:
            diagnosis['prose_projection'] = {
                'excerpts_not_evidence':True, 'omitted_characters':omitted,
                'original_prose_sha256':digest(json_bytes(original))}

    def _finish_facts(self, facts):
        """Closing needs candidate status and unresolved state, not read/edit context."""
        # Keep only existing observed version metadata for affected/active paths.
        # Empty fragments and visibility ranges cannot authorize a new judgment
        # or edit; closing can still name which originals were actually read.
        active_paths = set(self.latest_source_targets) | set(self.candidate.get('modified_paths', []))
        active_paths.update(item.get('path') for item in self.diagnosis.get('source_evidence', []))
        active_paths.update(facts['repair_workflow'].get('pending_recovery', []))
        facts['sources'] = {path:{**source, 'fragments': [], 'model_visible_ranges': []}
            for path,source in facts['sources'].items() if path in active_paths}
        facts['initial']['log_windows'] = []
        facts['initial']['failure_summary'] = {k:v for k,v in facts['initial']['failure_summary'].items()
            if k in ('total_lines','failure_stage','stage')}
        # The accepted hypothesis is a summary, explicitly unusable as current
        # source/log evidence. Version-bound references retain their real hashes.
        diagnosis = facts['current_diagnosis']
        facts['current_diagnosis'] = {k:v for k,v in diagnosis.items() if k in (
            'id','stage','status','hypothesis_status','log_lines','source_evidence',
            'missing_information','accepted_candidate_unresolved','next_action','next_step')}
        if self.accepted_candidate_unresolved:
            facts['current_diagnosis']['accepted_candidate_unresolved'] = deepcopy(self.accepted_candidate_unresolved)
        facts['current_diagnosis']['summary_not_evidence'] = True
        facts['current_diagnosis']['next_step'] = 'Call finish alone; report candidate and limitations.'
        initial = facts['initial']
        initial['case'] = {key:value for key,value in initial.get('case',{}).items() if key == 'case_id'}
        initial['environment'] = {key:value for key,value in initial.get('environment',{}).items()
            if key in ('source_arch','target_arch','direction')}
        for source in facts['sources'].values():
            source.pop('reread_required_for_omitted_ranges',None)
        workflow = facts['repair_workflow']
        gaps = workflow.get('gaps', diagnosis.get('gaps', []))
        workflow.pop('gaps_ref', None)
        workflow['gaps'] = [gap for gap in gaps if gap.get('status') in ('open','still_open')]
        for name in ('candidate_plan','candidate_plan_ref','candidate_execution','first_source_execution',
                     'transitions','first_effective_diagnosis','first_candidate_plan',
                     'first_apply_attempt','first_applied','duplicate_reads','rehydration_reads','read_only_rounds',
                     'consecutive_without_reasoning_progress','checkpoint_reason'):
            workflow.pop(name, None)
        for name in ('knowledge_results','discovered_file_paths','omitted_discovered_file_paths',
                     'log_window_index','observed_log_ranges','omitted_source_files','latest_edit_receipts'):
            facts.pop(name, None)
        facts['candidate'] = {k:v for k,v in facts['candidate'].items() if k in (
            'baseline_sha256','candidate_sha256','modified_paths','verification_status',
            'input_sha256','environment_sha256','target_arch')}
        committed = next((receipt for receipt in reversed(self.edit_receipts)
            if receipt.get('ok') is True and receipt.get('status') == 'committed'
            and receipt.get('candidate_sha256') == self.candidate.get('candidate_sha256')), None)
        if committed:
            facts['candidate']['committed_transaction'] = {key:deepcopy(committed[key]) for key in (
                'transaction_id','status','candidate_sha256','modified_paths')}
        facts['latest_tool_receipts'] = [receipt for receipt in facts['latest_tool_receipts'] if not receipt.get('ok')]
        # Fixed finish rules already state the validation limit. These repeated
        # explanations are not additional evidence, recovery state or authority.
        facts.pop('context_rule',None)
        facts.pop('followup_checks',None)
        self.visible = {}
        self.visible_log_lines = set()

    @staticmethod
    def _summary_log_lines(summary):
        # A line number/range alone does not expose its original log text.
        return {item['line'] for item in summary.get('candidates', [])
                if type(item.get('line')) is int and isinstance(item.get('text'), str)
                and item['text'].strip()}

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
        active = {g['id'] for g in workflow.get('gaps',diagnosis.get('gaps',[]))}
        observations = workflow.get('gap_observations',{})
        workflow['gap_observations'] = {k:{name:value for name,value in v.items()
            if name in ('attempt','target','target_ref','receipt_sha256','source_versions','knowledge_sha256','new_evidence')}
            for k,v in observations.items() if k in active}
        workflow['omitted_gap_observations'] = (workflow.get('omitted_gap_observations',0)
            + len(observations)-len(workflow['gap_observations']))
        transitions = workflow.pop('transitions',[])
        workflow['omitted_transitions'] = workflow.get('omitted_transitions',0)+len(transitions)
        for name in ('omitted_gap_observations','omitted_transitions'):
            if workflow[name] == 0:
                workflow.pop(name)
        for name in ('first_effective_diagnosis','first_candidate_plan','first_apply_attempt','first_applied'):
            workflow.pop(name,None)  # Complete events remain in the controller report/audit.
        # These cumulative counters do not grant an action or reset a read window.
        # The actual scope, failure counts, observations and recovery locks stay.
        for name in ('read_only_rounds','consecutive_without_reasoning_progress','duplicate_reads','rehydration_reads'):
            workflow.pop(name,None)
        gaps = workflow.get('gaps',diagnosis.get('gaps',[]))
        collection = 'repair_workflow.gaps' if 'gaps' in workflow else 'current_diagnosis.gaps'
        for gap_id,observation in workflow['gap_observations'].items():
            gap = next((gap for gap in gaps if gap['id'] == gap_id),None)
            reference = collection + ':' + gap_id
            if gap and observation.get('target') == gap['target']:
                observation.pop('target')
                observation['target_ref'] = reference
            elif (not gap or observation.get('target_ref') != reference
                    or self.workflow.get('gap_observations',{}).get(gap_id,{}).get('target') != gap['target']):
                # Reentrant compression may reuse only the exact pointer we
                # generated from a real private observation, never a guessed
                # target or an unbound public reference.
                observation.pop('target_ref',None)
            for name in ('source_versions','knowledge_sha256'):
                if not observation.get(name):
                    observation.pop(name,None)
        if workflow.get('candidate_plan') == diagnosis.get('candidate_plan') and workflow.get('candidate_plan'):
            workflow.pop('candidate_plan')
            workflow['candidate_plan_ref'] = 'current_diagnosis.candidate_plan'
        elif workflow.get('candidate_plan') is None:
            workflow.pop('candidate_plan',None)
        facts.pop('log_window_index',None)
        facts['budget'].pop('planned_followup_reservation',None)
        facts['budget'].pop('context_history_byte_limit',None)
        # Each removal is optional model context, never an audit mutation. Exact
        # source fragments and cited log lines are protected even if they alone
        # exceed the limit; the real request preview then fails closed.
        if type(byte_limit) is int:
            def size():
                return len(encoded([{'role':'user','content':encoded(facts)}]).encode('utf-8'))
            if size() > byte_limit:
                self._project_diagnosis_prose(diagnosis)
                diagnosis.pop('ok',None)
                if diagnosis.get('root_cause_confirmed') is False:
                    diagnosis.pop('root_cause_confirmed')
                diagnosis.pop('environment_ref',None)
                versions = {ref.get('path'):ref.get('sha256') for ref in diagnosis.get('source_evidence',[])}
                if diagnosis.get('source_versions') and diagnosis['source_versions'] == versions:
                    diagnosis.pop('source_versions')
                # The full soft forecast stays in request metrics. Real remaining
                # capacity and the selected wire/finish reservations are unchanged.
                facts['budget'].pop('planned_followup_reservation',None)
                lines = {int(match[1]):line for window in initial['log_windows']
                    for line in window['text'].splitlines(keepends=True)
                    if (match := re.match(r'^(\d+):',line))}
                for item in initial['failure_summary'].get('candidates',[]):
                    line = lines.get(item.get('line'))
                    if line and re.sub(r'^\d+:\s*','',line).rstrip('\r\n') == item.get('text'):
                        item.pop('text')
                        item['text_ref'] = 'log:' + str(item['line'])
                        item.pop('score',None)
                platform = initial.get('case',{}).get('platform')
                if isinstance(platform,dict):
                    environment = initial.get('environment',{})
                    for name in ('source_arch','target_arch','direction'):
                        if platform.get(name) == environment.get(name):
                            platform.pop(name,None)
                for source in facts['sources'].values():
                    visible = source['model_visible_ranges']
                    if all(any(a<=start and b>=end for a,b in visible) for start,end in source['observed_ranges']):
                        source.pop('reread_required_for_omitted_ranges',None)
            for name in ('knowledge_results','latest_edit_receipts','discovered_file_paths','latest_tool_receipts'):
                if size() <= byte_limit:
                    break
                values = facts.get(name,[])
                if name == 'latest_tool_receipts':
                    # Exact failure feedback remains available for correction.
                    keep = [x for x in values if not x.get('ok')]
                elif name == 'discovered_file_paths':
                    relevant = set(self._relevant_discovered_paths())
                    keep = [path for path in values if path in relevant]
                else:
                    keep = []
                facts[name] = keep
                facts['omitted_'+name] = (len(self.discovered_files)-len(keep)
                    if name == 'discovered_file_paths' else
                    facts.get('omitted_'+name,0)+len(values)-len(keep))
            paths = facts.get('discovered_file_paths')
            from .repair_workflow import canonical_target
            def observed_gap_read(gap):
                path = gap['target'].get('path')
                actual = self.workflow.get('gap_observations',{}).get(gap['id'],{})
                receipt_hash = actual.get('receipt_sha256')
                return (actual.get('tool')=='read_file' and actual.get('path')==path
                    and actual.get('target')==canonical_target(gap['target'])
                    and actual.get('sha256')==self.current_versions.get(path)
                    and self.sources.get(path,{}).get('sha256')==actual.get('sha256')
                    and isinstance(receipt_hash,str) and len(receipt_hash)==64
                    and all(char in '0123456789abcdef' for char in receipt_hash))
            first_gap_paths = {gap['target'].get('path') for gap in gaps
                if gap.get('status') in ('open','still_open') and gap['target']['tool']=='read_file'
                and not observed_gap_read(gap)}
            if (size() > byte_limit and paths and all(path in facts['sources'] for path in paths)
                    and not first_gap_paths.intersection(paths)):
                # Each exact path and current hash is already a source key. The
                # positive count of other omitted discoveries remains honest.
                # Preserve explicit discovery hints for a gap's first read.
                facts.pop('discovered_file_paths')
            if size() > byte_limit:
                # Before clipping relevant current source, remove surrounding
                # log chatter. Complete cited and causal originals survive.
                essential = self._essential_log_lines()
                for window in initial['log_windows']:
                    original = window['text']
                    window['text'] = ''.join(line for line in original.splitlines(keepends=True) if line in essential)
                    window['text_clipped'] = window.get('text_clipped',False) or window['text'] != original
                initial['log_windows'] = [window for window in initial['log_windows'] if window['text']]
            if size() > byte_limit:
                # Supplemental source prefixes may shrink, but known candidate
                # originals and explicit citation ranges must remain complete.
                # Actual failure/source bindings retain their complete observed
                # pages while they fit after unrelated pages are removed.
                ordered = list(reversed(list(facts['sources'].items())))
                ordered.sort(key=lambda item: bool(self._path_rank(item[0])[3] or self._path_rank(item[0])[5]))
                for path,source in ordered:
                    required = [] if facts.get('final_call') else self._required_source_pieces(path,self.sources[path])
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
                essential = self._essential_log_lines()
                for window in initial['log_windows']:
                    original = window['text']
                    kept = []
                    for line in original.splitlines(keepends=True):
                        if line in essential:
                            kept.append(line)
                    window['text'] = ''.join(kept)
                    window['text_clipped'] = window.get('text_clipped',False) or window['text'] != original
                initial['log_windows'] = [window for window in initial['log_windows'] if window['text']]
                facts['candidate'] = {k:v for k,v in facts['candidate'].items()
                    if k in ('baseline_sha256','candidate_sha256','modified_paths','verification_status','committed_transaction')}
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
        for name in list(facts):
            if name.startswith('omitted_') and facts[name] == 0:
                facts.pop(name)
        if not facts.get('latest_tool_receipts'):
            facts.pop('latest_tool_receipts',None)
        self.visible_log_lines = {int(n) for window in initial['log_windows']
            for n in re.findall(r'(?m)^(\d+):',window['text'])}
        self.visible_log_lines.update(self._summary_log_lines(initial['failure_summary']))

    def rebuild(self, level, budget):
        quotas = (24000, 8000, 2000)
        quota = quotas[level]
        finish_only = (budget.get('remaining_calls') == 1 or budget.get('allowed_tools') in (['finish'], ('finish',))
                       or bool(budget.get('finalize_reason')))
        adaptive = level == 2 and type(budget.get('context_history_byte_limit')) is int
        selected, self.visible = {}, {}
        ordered = sorted(self.sources.items(), key=lambda pair: self._rank(*pair), reverse=True)
        for path, state in ordered[:24]:
            fragments = ([] if finish_only else self._required_source_pieces(path,state) if level >= 1 else [])
            if adaptive and not finish_only:
                fragments = self._observed_pieces(state)
            used = sum(len(x['content'].encode('utf-8')) for x in fragments)
            quota -= used
            if fragments:
                self.visible[path] = deepcopy(fragments)
            # A new narrow read must survive adjustment. Leave room for existing
            # cited/key fragments too when the latest read is a very large page.
            file_quota = min(quota, max(1, quotas[level]//2)) if path in self.latest_source_targets and len(ordered)>1 else quota
            for fragment in sorted(state['fragments'], key=lambda x: x['observed_at'], reverse=True):
                if finish_only or adaptive or quota <= 0 or file_quota <= 0:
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
        eligible = [g for g in self.groups if all(self.current_versions.get(p) == h for p, h in g['source_versions'].items())
                    and not self._accepted_diagnosis_group(g)]
        groups = eligible[-2:] if level == 0 and not finish_only else []
        complete_group = False
        if level==1 and eligible and not finish_only:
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
        # Native source receipts and facts are alternative exact representations.
        # Keep each observed character once, with the original call/output pair.
        self._deduplicate_group_sources(selected, groups)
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
        cited = self._cited_log_lines()
        ranked_windows = sorted(windows, key=lambda w: (w['id'] == self.latest_log_window,
            any(w['line_start'] <= line < w['line_end'] for line in cited),
            any(w['id'].startswith(x+':') for x in initial_ids)), reverse=True)
        essential = self._essential_log_lines()
        key_windows = [w for w in ranked_windows if any(w['line_start'] <= line < w['line_end'] for line in cited)
            or any(line in essential for line in w.get('text','').splitlines(keepends=True))]
        key_windows += [w for w in ranked_windows if w not in key_windows][:(max(0,(12,6,3)[level]-len(key_windows)))]
        limit = 12000 if level == 0 else 4000 if level == 1 else 1500
        log_data = []
        seen_log_lines = set()
        per_window = max(1,limit//max(1,len(key_windows)))
        for w in key_windows:
            raw = w.get('text','')
            text = raw if adaptive and not finish_only else raw.encode('utf-8')[:min(per_window,limit)].decode('utf-8', errors='ignore')
            # Prefix clipping must never remove an explicitly cited original
            # line from the immutable log. Keep the full observed line.
            for line in raw.splitlines(keepends=True):
                match = re.match(r'^(\d+):',line)
                if (match and int(match[1]) in cited or line in essential) and line not in text:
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
        self.visible_log_lines.update(self._summary_log_lines(initial['failure_summary']))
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
        self._canonical_facts(facts)
        if finish_only:
            # Closing an unverified candidate does not make an old source-bound
            # diagnosis current. Only the model-visible next action changes.
            candidate_available = bool(self.candidate.get('modified_paths'))
            limitations = ['target_build_unverified']
            if self.diagnosis.get('status') == 'stale_after_source_change':
                limitations.append('stale_diagnosis')
                missing = facts['current_diagnosis'].setdefault('missing_information',[])
                refresh = 'Read current edited source before further source-dependent decisions.'
                if refresh not in missing:
                    missing.append(refresh)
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
            source_correction = facts['repair_workflow'].get('diagnosis_correction')
            if isinstance(source_correction,dict) and source_correction:
                source_correction['deferred_until_resumed'] = True
                limitations.append('unresolved_diagnosis_source')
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
            self._finish_facts(facts)
            selected = facts['sources']
        else:
            names = self.ranked_discovered_paths()
            cap = (120, 40, 15)[level]
            relevant = set(self._relevant_discovered_paths())
            facts['discovered_file_paths'] = [path for index,path in enumerate(names)
                                            if index < cap or path in relevant]
            facts['omitted_discovered_file_paths'] = len(names)-len(facts['discovered_file_paths'])
        if level == 2:
            self._compact_facts(facts,budget.get('context_history_byte_limit'))
        history = [{'role': 'user', 'content': encoded(facts)}]
        retained_failure = False
        bounded_failure_bytes = 0
        if level == 2 and eligible and not finish_only:
            recent = eligible[-1]['messages']
            native = any(message.get('type') == 'function_call' or message.get('tool_calls') for message in recent)
            failed = False
            for message in recent:
                raw = message.get('output') if message.get('type') == 'function_call_output' else message.get('content') if message.get('role') == 'tool' else None
                try:
                    receipt = json.loads(raw) if isinstance(raw, str) else None
                except ValueError:
                    continue
                if isinstance(receipt, dict) and receipt.get('ok') is False:
                    failed = True
            limit = budget.get('context_history_byte_limit')
            # Protect source/log facts first. A bounded native failure is an
            # optional complete group; never trim calls away from their outputs.
            proposed = deepcopy(facts)
            visible_before = deepcopy(self.visible)
            visible_logs_before = set(self.visible_log_lines)
            bounded_failure = native and failed and len(encoded(recent).encode('utf-8')) <= 2048
            bounded_failure_bytes = len(encoded(recent).encode('utf-8')) if bounded_failure else 0
            if bounded_failure:
                self._deduplicate_group_sources(proposed['sources'], eligible[-1:])
                if type(limit) is int:
                    # Repeated framing/rules may yield to the exact retry pair,
                    # but the source and log text selected above take priority.
                    originals = deepcopy(proposed['sources'])
                    log_originals = deepcopy(proposed['initial']['log_windows'])
                    compact = deepcopy(proposed)
                    self._compact_facts(compact, max(0, limit-len(encoded(recent).encode('utf-8'))-1))
                    if compact['sources'] == originals and compact['initial']['log_windows'] == log_originals:
                        proposed = compact
            proposed_history = [{'role': 'user', 'content': encoded(proposed)}]
            if (bounded_failure
                    and (type(limit) is not int or len(encoded(proposed_history + recent).encode('utf-8')) <= limit)):
                history = proposed_history
                selected = proposed['sources']
                self.visible = {path:deepcopy(source['fragments']) for path,source in selected.items()
                    if source['fragments']}
                self.visible_log_lines = {int(n) for window in proposed['initial']['log_windows']
                    for n in re.findall(r'(?m)^(\d+):',window['text'])}
                self.visible_log_lines.update(self._summary_log_lines(proposed['initial']['failure_summary']))
                groups = eligible[-1:]
                retained_failure = True
                # Mixed read-only batches may contain current source/log text
                # alongside a failure. Only the retained exact outputs supply it.
                for message in recent:
                    raw = message.get('output') if message.get('type') == 'function_call_output' else message.get('content') if message.get('role') == 'tool' else None
                    try:
                        receipt = json.loads(raw) if isinstance(raw, str) else None
                    except ValueError:
                        continue
                    if not isinstance(receipt, dict) or not receipt.get('ok'):
                        continue
                    if receipt.get('kind') == 'log':
                        self.visible_log_lines.update(int(n) for n in re.findall(r'(?m)^(\d+):', receipt.get('text', '')))
                    items = [receipt] if 'path' in receipt and 'content' in receipt else receipt.get('matches', [])
                    for item in items:
                        if self.current_versions.get(item.get('path')) != item.get('sha256'):
                            continue
                        content = item.get('content', item.get('text', ''))
                        self.visible.setdefault(item['path'], []).append({'offset': item['offset'],
                            'end_offset': item['offset'] + len(content), 'content': content})
            else:
                self.visible = visible_before
                self.visible_log_lines = visible_logs_before
        for group in groups:
            history.extend(deepcopy(group['messages']))
        self.last_rebuild = {'compressed_groups': len(self.groups)-len(groups),
                             'retained_source_paths': list(selected), 'level': level,
                             'retained_complete_source_group': complete_group,
                             'retained_recent_tool_group': bool(level==1 and groups),
                             'retained_recent_failure_group': retained_failure,
                             'bounded_recent_failure_group_bytes': bounded_failure_bytes,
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
            from .diagnosis_contract import log_visibility_refusal
            rejected = AgentError('log_reference_not_model_visible')
            rejected.refusal = log_visibility_refusal(data, self.visible_log_lines)
            raise rejected
        for index,citation in enumerate(data.get('source_evidence',[])):
            path=citation['path']
            if self.current_versions.get(path)!=citation['sha256'] or not self.visible.get(path):
                from .diagnosis_contract import source_visibility_refusal
                code='source_reference_not_current_model_visible'
                kind,member=('source_path','path') if path not in self.current_versions else (
                    ('source_version','sha256') if self.current_versions.get(path)!=citation['sha256']
                    else ('source_original','path'))
                rejected=AgentError(code)
                rejected.refusal=source_visibility_refusal(data,index,code,kind,member,
                    self.sources,self.current_versions,self.visible,self.visible_log_lines)
                raise rejected
            if 'offset' in citation or 'end_offset' in citation:
                a,b=citation.get('offset'),citation.get('end_offset')
                if type(a) is not int or type(b) is not int or not a<b or not any(x<=a and y>=b for x,y in merged([[p['offset'],p['end_offset']] for p in self.visible[path]])):
                    from .diagnosis_contract import source_visibility_refusal
                    code='source_reference_range_not_model_visible'
                    rejected=AgentError(code)
                    rejected.refusal=source_visibility_refusal(data,index,code,'source_range','offset',
                        self.sources,self.current_versions,self.visible,self.visible_log_lines)
                    raise rejected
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
                from .source_tools import search_paths
                observation=self.workflow.get('gap_observations',{}).get(gap['id'],{})
                if observation.get('target')!=canonical_target(target) or not observation.get('receipt_sha256'):
                    raise AgentError('gap_resolution_requires_target_evidence')
                if target['tool']=='search_text' and observation.get('source_versions')!={
                    p:self.current_versions[p] for p in search_paths(self.current_versions,target.get('pattern','*'))}:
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
