"""Deterministic failure context; raw logs are never rewritten."""
import hashlib
import json
import re
from pathlib import Path

_STAGE = re.compile(r'Executing\((%\w+)\)|EVIDENT_STAGE=(%?\w+)')
_BAD = re.compile(r'Bad exit status.*\((%\w+)\)')
_ERROR = re.compile(r'error:|fatal error:|\bFAILED\b|\bERROR\b|Error:|Error\b|Hunk .*FAILED|No such file', re.I)


def classify_dependency_failure(log: str) -> dict:
    result = dict(status='environment_error', failure_class='dependency_environment_error', recoverable=False)
    for line in reversed(log.splitlines()):
        if not line.startswith('EVIDENT_DEPENDENCY='):
            continue
        try:
            evidence = json.loads(line.split('=', 1)[1])
            result['dependency_evidence'] = evidence
            if (evidence.get('repository_healthy') is True and evidence.get('provider_missing') is True
                    and isinstance(evidence.get('original_requirements'), list)
                    and evidence.get('requirement')
                    and evidence['requirement'] not in evidence['original_requirements']):
                result.update(status='failed', failure_class='candidate_dependency_missing', recoverable=True)
        except (ValueError, TypeError, KeyError):
            pass
        break
    return result


def summarize_failure(log_path: Path, candidate_sha256: str, exit_code: int | None) -> dict:
    raw = Path(log_path).read_bytes()
    lines = raw.decode('utf-8', errors='replace').splitlines()
    starts = [(i, m.group(1) or m.group(2)) for i, line in enumerate(lines)
              if (m := _STAGE.search(line))]
    failed = [m.group(1) for line in lines if (m := _BAD.search(line))]
    stage = failed[-1] if failed else starts[-1][1] if starts else 'unknown'
    start = next((i for i, s in reversed(starts) if s == stage), 0)
    stop = next((i for i, _ in starts if i > start), len(lines))
    # Do not mix recovered dependency/download incidents into later RPM phases.
    points = [i for i in range(start, stop) if _ERROR.search(lines[i])
              and 'bad exit status' not in lines[i].lower()]
    spans = []
    for i in points:
        a, b = max(start, i - 4), min(stop, i + 5)
        if spans and a <= spans[-1][1]:
            spans[-1] = (spans[-1][0], b)
        else:
            spans.append((a, b))
    if not spans and stage != 'unknown':
        spans = [(max(start, stop - 24), stop)]
    groups, remaining, truncated = [], 30000, len(spans) > 8
    for a, b in spans[:8]:
        text = '\n'.join(lines[a:b])
        truncated |= len(text) > remaining
        if remaining <= 0:
            break
        groups.append({'start_line': a + 1, 'end_line': b, 'text': text[:remaining]})
        remaining -= len(groups[-1]['text'])
    failure_class = {'%prep': 'prepare_failed', '%build': 'compile_failed',
                     '%check': 'tests_failed', '%install': 'install_failed'}.get(stage, 'unknown')
    return dict(stage=stage, failure_class=failure_class, error_groups=groups,
                log_path=str(Path(log_path).resolve()), log_sha256=hashlib.sha256(raw).hexdigest(),
                candidate_sha256=candidate_sha256, exit_code=exit_code, truncated=bool(truncated))
