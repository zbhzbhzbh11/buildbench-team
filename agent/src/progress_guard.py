"""Stable repetition identity, without package names or model prose as progress."""
from .common import digest, json_bytes


def signature(actions, receipts):
    rows = []
    for action, receipt in zip(actions, receipts):
        action = action if isinstance(action, dict) else {}
        if receipt.get('ok') is False:
            paths = set()
            if isinstance(action.get('path'), str):
                paths.add(action['path'])
            for edit in action.get('edits', []) if isinstance(action.get('edits', []), list) else []:
                if isinstance(edit, dict) and isinstance(edit.get('path'), str):
                    paths.add(edit['path'])
            rows.append({'action': action.get('action'), 'paths': sorted(paths),
                         'error': receipt.get('error_code') or receipt.get('error'),
                         'condition_sha256': receipt.get('condition_sha256'),
                         'source_version': receipt.get('source_version'),
                         'rejection_category': receipt.get('rejection_category')})
        else:
            # Purpose/issue wording and probe counters are administrative labels.
            # Keep actual query, range, source hash, contents and edit results.
            rows.append({'action': {k:v for k,v in action.items() if k != 'inquiry'},
                         'receipt': {k:v for k,v in receipt.items() if k != 'inquiry_probe'}})
    return digest(json_bytes(rows))


def facts(actions, receipts):
    """Observed items, independent of batching and overlapping log windows.

    Source pages keep their hash and exact range. This is a conservative loop
    detector, not a semantic judgment that a different probe is useful.
    """
    found = []
    for action, receipt in zip(actions, receipts):
        if receipt.get('ok') and action and action.get('action')=='search_knowledge':
            found.append(digest(json_bytes({'knowledge':receipt.get('items',[]),
                                            'deferred':receipt.get('deferred',[])})))
            continue
        if receipt.get('ok') and isinstance(receipt.get('matches'),list) and not receipt['matches']:
            found.append(digest(json_bytes({'empty_search':action.get('action')})))
            continue
        if receipt.get('ok') and isinstance(receipt.get('evidence_ids'),list):
            found.extend(receipt['evidence_ids'] or ['no_new_source_or_log_evidence'])
            continue
        if receipt.get('ok') and action and action.get('action')=='record_hypothesis':
            # Rewording a judgment, label, gap or prediction is not new evidence.
            found.append(digest(json_bytes({'hypothesis_receipts':sorted(set(
                receipt.get('support_ids',[])+receipt.get('counter_ids',[])))})))
            continue
        if receipt.get('ok') and receipt.get('kind') == 'log':
            lines = receipt.get('text', '').splitlines()
            if lines:
                found.extend(digest(json_bytes({'log':receipt.get('path'), 'line':line})) for line in lines)
                continue
            # A deduplicated window contains no newly returned log content.
            if receipt.get('already_visible_lines'):
                continue
        if receipt.get('ok') and isinstance(receipt.get('files'), list) and receipt['files']:
            found.extend(digest(json_bytes({'file_entry':entry})) for entry in receipt['files'])
            continue
        found.append(signature([action], [receipt]))
    return found


def gains_observation(before, after):
    """Restoring current source edit authority is real progress after projection."""
    for path, observed in after.items():
        old = before.get(path, {})
        covered = old.get('ranges', []) if old.get('sha256') == observed['sha256'] else []
        for start, end in observed.get('ranges', []):
            if end > start and not any(left <= start and right >= end for left, right in covered):
                return True
    return False
