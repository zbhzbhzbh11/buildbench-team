"""Bounded observed analysis pages, separated by candidate and semantic call.

Only returned list entries contribute coverage. Page completion is an endpoint,
not a claim that earlier pages were observed or that a scan verified a build.
"""
from copy import deepcopy
import json
from .common import digest, json_bytes


PAGE_KEYS = {
    'inspect_build': ('dependencies', 'commands', 'build_systems', 'generator_references', 'warnings'),
    'inspect_impact': ('related_sites', 'warnings'),
    'inspect_relations': ('sites', 'artifact_paths', 'warnings'),
    'inspect_errors': ('items',),
}


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _ranges(spans):
    merged = []
    for left, right in sorted(spans):
        if right <= left:
            continue
        if merged and left <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], right)
        else:
            merged.append([left, right])
    return merged


class PagedFindings:
    MAX_SCANS = 8
    MAX_PAGES = 32
    MAX_ENTRIES = 512
    MAX_BYTES = 65536

    def __init__(self):
        self.scans = {}
        self.omitted_pages = 0

    def clear(self):
        self.scans.clear()
        self.omitted_pages = 0

    def export(self):
        return deepcopy({'scans': self.scans, 'omitted_pages': self.omitted_pages})

    def restore(self, data):
        self.scans = deepcopy(data['scans'])
        self.omitted_pages = data['omitted_pages']
        self._bound()

    def _counts(self):
        pages = [page for scan in self.scans.values() for page in scan['pages'].values()]
        entries = sum(len(page.get(key, [])) for scan in self.scans.values()
                      for page in scan['pages'].values() for key in PAGE_KEYS[scan['tool']])
        return len(pages), entries

    def _bound(self):
        while self.scans:
            pages, entries = self._counts()
            if (len(self.scans) <= self.MAX_SCANS and pages <= self.MAX_PAGES
                    and entries <= self.MAX_ENTRIES and len(json_bytes(self.export())) <= self.MAX_BYTES):
                break
            # FIFO by scan and then page. Never retain fabricated/truncated content
            # to fit storage: discard whole observations with a visible count.
            key = next(iter(self.scans))
            scan = self.scans[key]
            scan['pages'].pop(next(iter(scan['pages'])))
            self.omitted_pages += 1
            if not scan['pages']:
                del self.scans[key]

    def observe(self, tool, receipt, candidate, arguments=None):
        version = candidate.get('candidate_sha256')
        cached_version = receipt.get('analysis_cache', {}).get('candidate_sha256', version)
        if not version or cached_version != version:
            self.omitted_pages += 1
            return
        # Metadata attached by the controller is transport/audit information,
        # not part of an analysis observation's identity.
        page = deepcopy({k: v for k, v in receipt.items() if k not in ('analysis_cache', 'inquiry_probe')})
        known = arguments is not None or tool in ('inspect_impact', 'inspect_errors')
        args = {k: deepcopy(v) for k, v in (arguments or {}).items() if k not in ('action', 'offset', 'limit')}
        if tool == 'inspect_build' and args.get('paths') is None:
            args.pop('paths', None)
        if tool == 'inspect_relations':
            args.setdefault('relation', 'all')
        identity = [tool, version, args]
        if not known:
            # Legacy callers lack the true scan scope: keep individual receipts,
            # never silently combine potentially different queries.
            identity.append(page)
        key = digest(_canonical(identity))
        scan = self.scans.setdefault(key, {'tool': tool, 'candidate_sha256': version,
            'arguments': args, 'identity_known': known, 'pages': {}})
        scan['pages'].setdefault(digest(_canonical(page)), page)
        self._bound()

    @staticmethod
    def _project_scan(scan):
        tool = scan['tool']
        keys = PAGE_KEYS[tool]
        result = {k: deepcopy(scan[k]) for k in ('tool', 'candidate_sha256', 'arguments', 'identity_known')}
        result.update({key: [] for key in keys})
        result['page_metadata'] = []
        spans = []
        list_spans = {key: [] for key in keys}
        seen = {key: set() for key in keys}
        totals = set()
        damaged = False
        zero_observed = False
        pages = sorted(scan['pages'].values(), key=lambda page: page.get('offset', 0))
        for page in pages:
            result['page_metadata'].append({k: deepcopy(v) for k, v in page.items() if k not in keys})
            offset, total = page.get('offset'), page.get('total')
            valid = type(offset) is int and offset >= 0 and type(total) is int and total >= 0
            if valid:
                totals.add(total)
                zero_observed |= offset == 0 and total == 0
                width = max((len(page.get(key, [])) for key in keys), default=0)
                spans.append((offset, min(total, offset + width)))
            else:
                damaged = True
            damaged |= bool(page.get('analysis_truncated') or page.get('evidence_truncated'))
            for key in keys:
                entries = page.get(key, [])
                if valid:
                    list_spans[key].append((offset, min(total, offset + len(entries))))
                for entry in entries:
                    damaged |= isinstance(entry, dict) and bool(entry.get('entry_truncated'))
                    token = _canonical(entry)
                    if token not in seen[key]:
                        seen[key].add(token)
                        result[key].append(deepcopy(entry))
        ranges = _ranges(spans)
        total = next(iter(totals)) if len(totals) == 1 else None
        all_pages = (scan['identity_known'] and total is not None
                     and (ranges == [[0, total]] if total else zero_observed))
        result['coverage'] = {'ranges': ranges, 'lists': {k: _ranges(v) for k, v in list_spans.items()},
            'total': total, 'all_pages_observed': bool(all_pages)}
        result['retained_entries_complete'] = bool(all_pages and not damaged)
        # scan_complete, source_observed, repair_verified and warnings stay in
        # their original page metadata. Coverage adds no verification authority.
        return result

    def projected(self):
        result = {}
        for scan in self.scans.values():
            result.setdefault(scan['tool'], {'scans': []})['scans'].append(self._project_scan(scan))
        pages, entries = self._counts()
        result['analysis_retention'] = {'retained_pages': pages, 'retained_entries': entries,
            'omitted_pages': self.omitted_pages, 'bytes': len(json_bytes(self.export())),
            'grants_source_observation': False}
        return result

    def select(self, byte_limit, preferred_paths=()):
        """Choose whole facts; retained coverage and display coverage are distinct.

        All observed warnings and interpretation metadata travel with a displayed
        scan. If that bundle cannot fit, omit the scan rather than hide a warning.
        Retained scope insertion order supplies deterministic scope priority without new state.
        """
        from .candidate_projection import overview_bytes
        preferred = set(preferred_paths)
        full = [(key, scan, self._project_scan(scan)) for key, scan in reversed(list(self.scans.items()))]
        # Round-robin across tools before admitting another scope of one tool.
        tools = {}
        for item in full:
            tools.setdefault(item[1]['tool'], []).append(item)
        ordered = []
        while any(tools.values()):
            for queue in tools.values():
                if queue:
                    ordered.append(queue.pop(0))
        facts = {}
        selected = []

        def metadata(pages):
            groups = {}
            for page in pages:
                navigation = {k: v for k, v in page.items() if k in ('offset', 'next_offset')}
                content = {k: v for k, v in page.items() if k not in navigation}
                token = _canonical(content)
                groups.setdefault(token, {**deepcopy(content), 'page_observations': []})['page_observations'].append(navigation)
            return list(groups.values())

        def refresh(view, original, origins):
            counts = {}
            for key in PAGE_KEYS[view['tool']]:
                spans = [span for entry in view[key] for span in origins[key][_canonical(entry)]]
                counts[key] = {'shown': len(view[key]), 'omitted': len(original[key]) - len(view[key]),
                               'ranges': _ranges(spans)}
            omitted = sum(item['omitted'] for item in counts.values())
            view['display'] = {'complete': omitted == 0, 'shown_entries': sum(item['shown'] for item in counts.values()),
                               'omitted_entries': omitted, 'lists': counts}

        for scan_id, raw, original in ordered:
            keys = PAGE_KEYS[raw['tool']]
            # Warnings are indivisible interpretation context, but a giant
            # bundle must not crowd every other category out of the slot.
            if original.get('warnings') and overview_bytes(original['warnings']) > byte_limit // 2:
                continue
            origins = {key: {} for key in keys}
            for page in raw['pages'].values():
                for key in keys:
                    for i, entry in enumerate(page.get(key, [])):
                        offset = page.get('offset')
                        spans = origins[key].setdefault(_canonical(entry), [])
                        if type(offset) is int and offset >= 0:
                            spans.append((offset + i, offset + i + 1))
            view = {k: deepcopy(v) for k, v in original.items() if k not in keys}
            view.update(scan_id=scan_id, coverage_scope='internally_retained_observations')
            view['page_metadata'] = metadata(original['page_metadata'])
            for key in keys:
                view[key] = deepcopy(original[key]) if key == 'warnings' else []
            refresh(view, original, origins)
            destination = facts.setdefault(raw['tool'], {'scans': []})['scans']
            destination.append(view)
            if overview_bytes(facts) > byte_limit:
                destination.pop()
                if not destination:
                    del facts[raw['tool']]
                continue
            selected.append((view, original, origins))
        # A category gets one opportunity per round; oversized entries are
        # skipped whole so they cannot block smaller complete facts behind them.
        queues = []
        for view, original, origins in selected:
            for key in PAGE_KEYS[view['tool']]:
                if key == 'warnings':
                    continue
                entries = sorted(original[key], key=lambda entry: 0 if
                                 (entry.get('path') if isinstance(entry, dict) else entry if isinstance(entry, str) else None)
                                 in preferred else 1)
                queues.append((view, original, origins, key, list(entries)))
        while any(queue[-1] for queue in queues):
            for view, original, origins, key, entries in queues:
                while entries:
                    entry = entries.pop(0)
                    # No individual optional fact may consume over half the slot.
                    if overview_bytes(entry) > byte_limit // 2:
                        continue
                    view[key].append(deepcopy(entry))
                    refresh(view, original, origins)
                    if overview_bytes(facts) <= byte_limit:
                        break
                    view[key].pop()
                    refresh(view, original, origins)
        displayed = sum(len(value['scans']) for value in facts.values())
        complete = displayed == len(full) and all(view['display']['complete'] for view, _, _ in selected)
        return facts, {'retained_scans': len(full), 'shown_scans': displayed,
                       'omitted_scans': len(full) - displayed, 'complete': complete}
