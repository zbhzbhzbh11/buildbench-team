"""Read-only Linux clock capture, independent of Agent/model/build machinery.

Legacy time.time() -> time.monotonic() pairs retain every interval, including the
first one, under the existing 100ms limit. Extra bracketed read paths diagnose
pairing delays and libc/direct-syscall disagreements; they cannot clear a
legacy failure. An observed stable window does not establish a permanent fix.
Import performs no reads, writes, syscalls, or system changes.
"""
from __future__ import annotations

import argparse
import copy
import ctypes
import json
import math
import platform
import sys
import time
from pathlib import Path

SCHEMA = 'wsl-clock-diagnostics.1'
THRESHOLD_SECONDS = .1
THRESHOLD_NS = 100_000_000


def _number(value, field):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(field + ': finite numeric value required')
    return value


def _ns(value, field):
    if type(value) is not int or value < 0:
        raise ValueError(field + ': nonnegative integer nanoseconds required')
    return value


def _legacy(rows):
    pairs = []
    for index, row in enumerate(rows):
        pair = row['legacy']
        wall = _number(pair['wall'], 'legacy.wall')
        mono = _number(pair['mono'], 'legacy.mono')
        if index and mono <= pairs[-1][1]:
            raise ValueError('legacy.monotonic did not advance')
        pairs.append((wall, mono))
    intervals = []
    for index in range(1, len(pairs)):
        delta_wall = pairs[index][0] - pairs[index - 1][0]
        delta_mono = pairs[index][1] - pairs[index - 1][1]
        intervals.append({'end_sample_index': index, 'wall_delta_seconds': delta_wall,
                          'mono_delta_seconds': delta_mono,
                          'jump_seconds': delta_wall - delta_mono})
    worst = max(intervals, key=lambda item: abs(item['jump_seconds']))
    maximum = abs(worst['jump_seconds'])
    span = pairs[-1][1] - pairs[0][1]
    return {'status': 'available', 'passed': maximum <= THRESHOLD_SECONDS,
            'maximum_abs_jump_seconds': maximum,
            'worst_interval_index': worst['end_sample_index'],
            'actual_span_seconds': span, 'interval_count': len(intervals),
            'observed_frequency_hz': len(intervals) / span, 'intervals': intervals}


def _brackets(rows, name, reference=False):
    bounds = []
    previous_after = None
    previous_clock = None
    key = 'clock_ns' if reference else 'wall_ns'
    for row in rows:
        pair = row['references'][name] if reference else row[name]
        before = _ns(pair['mono_before_ns'], name + '.mono_before_ns')
        after = _ns(pair['mono_after_ns'], name + '.mono_after_ns')
        clock = _ns(pair[key], name + '.' + key)
        width = _ns(pair['pair_width_ns'], name + '.pair_width_ns')
        if after < before or width != after - before:
            raise ValueError(name + ': invalid or inconsistent bracket width')
        if previous_after is not None and before <= previous_after:
            raise ValueError(name + ': monotonic bracket did not advance')
        if reference and previous_clock is not None and clock <= previous_clock:
            raise ValueError(name + ': reference clock did not advance')
        bounds.append((clock - after, clock - before, width))
        previous_after, previous_clock = after, clock
    intervals = []
    for index in range(1, len(bounds)):
        lower = bounds[index][0] - bounds[index - 1][1]
        upper = bounds[index][1] - bounds[index - 1][0]
        minimum = lower if lower > 0 else -upper if upper < 0 else 0
        intervals.append({'end_sample_index': index, 'offset_delta_lower_ns': lower,
                          'offset_delta_upper_ns': upper,
                          'maximum_abs_drift_ns': max(abs(lower), abs(upper)),
                          'minimum_proven_drift_ns': minimum,
                          'pairing_uncertainty_ns': upper - lower})
    maximum = max(item['maximum_abs_drift_ns'] for item in intervals)
    width = max(item[2] for item in bounds)
    return {'status': 'available', 'passed': maximum <= THRESHOLD_NS and width <= THRESHOLD_NS,
            'maximum_drift_bound_ns': maximum,
            'minimum_proven_drift_ns': max(item['minimum_proven_drift_ns'] for item in intervals),
            'maximum_pair_width_ns': width,
            'maximum_pairing_uncertainty_ns': max(item['pairing_uncertainty_ns'] for item in intervals),
            'intervals': intervals}, bounds


def analyze_record(record):
    """Recompute every score from raw values, failing closed on malformed data."""
    result = {'valid': False, 'stable': False, 'errors': [],
              'scope': 'Observed diagnostic window only; never proof of a permanent clock repair',
              'threshold_seconds': THRESHOLD_SECONDS,
              'first_interval_included': True}
    try:
        if record['schema_version'] != SCHEMA or record['threshold_seconds'] != THRESHOLD_SECONDS:
            raise ValueError('schema or fixed 100ms threshold differs')
        interval = _number(record['sample_interval_seconds'], 'sample_interval_seconds')
        duration = _number(record['requested_duration_seconds'], 'requested_duration_seconds')
        if not 0 < interval <= 1 or not 0 < duration <= 600:
            raise ValueError('invalid requested duration or cadence')
        rows = record['samples']
        if type(rows) is not list or len(rows) < 2:
            raise ValueError('at least two actual samples required')
        result['sample_count'] = len(rows)
        result['requested_sample_interval_seconds'] = interval
        result['legacy'] = _legacy(rows)
        result['vdso'], vdso_bounds = _brackets(rows, 'vdso')
        result['references'] = {}
        for name in ('monotonic_raw', 'boottime'):
            result['references'][name], _ = _brackets(rows, name, reference=True)
        host = record['platform']
        if host['system'] != 'Linux' or not isinstance(host['machine'], str) or not host['machine']:
            raise ValueError('Linux clock platform metadata missing or invalid')
        syscall = host['direct_syscall']
        if syscall['status'] == 'available':
            abi = syscall['process_abi']
            if any(type(abi[name]) is not int or abi[name] != 8 for name in ('pointer_bytes', 'long_bytes')):
                raise ValueError('direct syscall requires native 64-bit pointer and long ABI')
            expected_number = {'x86_64': 228, 'amd64': 228, 'aarch64': 113, 'arm64': 113}.get(host['machine'].lower())
            if type(syscall['number']) is not int or syscall['number'] != expected_number:
                raise ValueError('direct syscall number differs from supported architecture')
            result['syscall'], syscall_bounds = _brackets(rows, 'syscall')
            gaps = []
            for index, (fast, direct) in enumerate(zip(vdso_bounds, syscall_bounds)):
                gap = max(0, direct[0] - fast[1], fast[0] - direct[1])
                gaps.append({'sample_index': index, 'offset_gap_lower_bound_ns': gap,
                             'offset_difference_lower_ns': direct[0] - fast[1],
                             'offset_difference_upper_ns': direct[1] - fast[0]})
            maximum_gap = max(item['offset_gap_lower_bound_ns'] for item in gaps)
            # All possible differences must fit the same 100ms limit, not just their minimum gap.
            maximum_bound = max(max(abs(item['offset_difference_lower_ns']),
                                    abs(item['offset_difference_upper_ns'])) for item in gaps)
            result['vdso_syscall'] = {'status': 'available', 'passed': maximum_bound <= THRESHOLD_NS,
                'maximum_offset_gap_ns': maximum_gap, 'maximum_offset_difference_bound_ns': maximum_bound,
                'samples': gaps}
        elif syscall['status'] == 'unsupported' and syscall.get('reason'):
            if any(row.get('syscall') is not None for row in rows):
                raise ValueError('unsupported syscall has contradictory actual samples')
            result['syscall'] = {'status': 'missing', 'passed': False, 'reason': syscall['reason']}
            result['vdso_syscall'] = {'status': 'missing', 'passed': False}
        else:
            raise ValueError('direct syscall capability missing or invalid')
        result['coverage_sufficient'] = result['legacy']['actual_span_seconds'] >= duration
        result['valid'] = True
        result['stable'] = bool(result['coverage_sufficient'] and result['legacy']['passed']
            and result['vdso']['passed'] and result['syscall']['passed'] and result['vdso_syscall']['passed']
            and all(item['passed'] for item in result['references'].values()))
    except (KeyError, TypeError, ValueError, IndexError, OverflowError) as error:
        result['errors'].append(str(error))
    return result


class _DirectClock:
    """Linux clock_gettime syscall, bypassing libc/vDSO; instantiated only during collection."""
    def __init__(self):
        machine = platform.machine().lower()
        abi = {'pointer_bytes': ctypes.sizeof(ctypes.c_void_p), 'long_bytes': ctypes.sizeof(ctypes.c_long)}
        numbers = {'x86_64': 228, 'amd64': 228, 'aarch64': 113, 'arm64': 113}
        if not sys.platform.startswith('linux') or machine not in numbers:
            self.capability = {'status': 'unsupported', 'reason': 'unsupported_linux_architecture:' + machine,
                               'process_abi': abi}
            return
        if abi != {'pointer_bytes': 8, 'long_bytes': 8}:
            self.capability = {'status': 'unsupported', 'reason': 'unsupported_clock_syscall_process_abi',
                               'process_abi': abi}
            return
        self.number = numbers[machine]
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.libc.syscall.restype = ctypes.c_long
        self.capability = {'status': 'available', 'number': self.number, 'process_abi': abi}

    def read(self, clock_id):
        class Timespec(ctypes.Structure):
            _fields_ = [('tv_sec', ctypes.c_long), ('tv_nsec', ctypes.c_long)]
        value = Timespec()
        code = self.libc.syscall(ctypes.c_long(self.number), ctypes.c_int(clock_id), ctypes.byref(value))
        if code != 0:
            error = ctypes.get_errno()
            raise OSError(error, 'direct clock_gettime syscall failed')
        if not 0 <= value.tv_nsec < 1_000_000_000:
            raise ValueError('direct clock_gettime returned invalid timespec')
        return value.tv_sec * 1_000_000_000 + value.tv_nsec


def _sample(direct):
    # Keep legacy call order and original float readings; never substitute bracketed midpoint values.
    legacy = {'wall': time.time(), 'mono': time.monotonic()}
    def bracket(read, clock_id, reference=False):
        before = read(1)
        clock = read(clock_id)
        after = read(1)
        return {'mono_before_ns': before, 'clock_ns' if reference else 'wall_ns': clock,
                'mono_after_ns': after, 'pair_width_ns': after - before}
    return {'legacy': legacy, 'vdso': bracket(time.clock_gettime_ns, 0),
            'syscall': bracket(direct.read, 0) if direct.capability['status'] == 'available' else None,
            'references': {'monotonic_raw': bracket(time.clock_gettime_ns, 4, True),
                           'boottime': bracket(time.clock_gettime_ns, 7, True)}}


def collect(duration_seconds=90, interval_seconds=.05):
    """Collect a finite read-only window. Linux clock IDs are intentional, fixed read-only inputs."""
    duration = _number(duration_seconds, 'duration_seconds')
    interval = _number(interval_seconds, 'interval_seconds')
    if not 0 < duration <= 600 or not 0 < interval <= 1:
        raise ValueError('duration must be (0,600], interval (0,1] seconds')
    if duration / interval > 20_000:
        raise ValueError('requested window exceeds finite 20000-interval limit')
    if not sys.platform.startswith('linux') or not hasattr(time, 'clock_gettime_ns'):
        raise ValueError('unsupported_platform: Linux clock_gettime_ns is required')
    direct = _DirectClock()
    rows = [_sample(direct)]
    start = rows[0]['legacy']['mono']
    maximum_samples = math.ceil(duration / interval) + 2
    while rows[-1]['legacy']['mono'] - start < duration and len(rows) < maximum_samples:
        time.sleep(interval)
        rows.append(_sample(direct))
    return {'schema_version': SCHEMA, 'threshold_seconds': THRESHOLD_SECONDS,
            'sample_interval_seconds': interval, 'requested_duration_seconds': duration,
            'platform': {'system': platform.system(), 'machine': platform.machine(),
                'python': platform.python_version(), 'direct_syscall': direct.capability,
                'fast_clock_path': 'Python clock_gettime_ns via libc; usually vDSO, not assumed proven'},
            'collection_status': ('complete' if rows[-1]['legacy']['mono'] - start >= duration
                                  else 'sample_limit_reached'),
            'samples': rows}


def write_capture(output, record):
    """Write one new JSON file; retain actual arrays and derived assessment separately."""
    score = analyze_record(record)
    if not score['valid']:
        raise ValueError('invalid clock record: ' + repr(score['errors']))
    saved = copy.deepcopy(record)
    saved['assessment'] = score
    encoded = json.dumps(saved, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    with Path(output).open('x', encoding='utf-8', newline='\n') as stream:
        stream.write(encoded)
    return saved


def read_capture(output):
    """Read exact raw samples; stored pass flags never replace recomputation."""
    record = json.loads(Path(output).read_text(encoding='utf-8'))
    score = analyze_record(record)
    if not score['valid'] or record.get('assessment') != score:
        raise ValueError('invalid clock record or stored assessment differs from actual samples')
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='new exclusive JSON path')
    parser.add_argument('--seconds', type=float, default=90)
    parser.add_argument('--interval', type=float, default=.05)
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error('output already exists; no retry or overwrite')
    try:
        saved = write_capture(args.output, collect(args.seconds, args.interval))
    except (OSError, ValueError) as error:
        parser.exit(2, str(error) + '\n')
    score = saved['assessment']
    print(json.dumps({'output': str(args.output), 'valid': score['valid'], 'stable': score['stable'],
        'sample_count': score.get('sample_count'), 'scope': score['scope'],
        'legacy_maximum_abs_jump_seconds': score['legacy']['maximum_abs_jump_seconds'],
        'vdso_maximum_drift_bound_ns': score['vdso']['maximum_drift_bound_ns'],
        'syscall_status': score['syscall']['status']}, ensure_ascii=False))
    return 0 if saved['assessment']['stable'] else 1


if __name__ == '__main__':
    sys.exit(main())
