"""Pure clock scoring plus real exclusive JSON round trips; no model/build APIs."""
import copy
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SOURCE = pathlib.Path(__file__).resolve().parents[1] / 'wsl_clock_diagnostics.py'


def fixture():
    # Three samples, two 50ms intervals. The first realtime/monotonic offset is 9 seconds.
    rows = []
    for mono, wall in ((1_000_000_000, 10_000_000_000),
                       (1_050_000_000, 10_050_000_000),
                       (1_100_000_000, 10_100_000_000)):
        pair = {'mono_before_ns': mono, 'wall_ns': wall,
                'mono_after_ns': mono + 10_000, 'pair_width_ns': 10_000}
        rows.append({'legacy': {'mono': mono / 1e9, 'wall': wall / 1e9},
                     'vdso': dict(pair), 'syscall': dict(pair),
                     'references': {
                         'monotonic_raw': {'mono_before_ns': mono, 'clock_ns': mono + 1_000,
                                           'mono_after_ns': mono + 10_000, 'pair_width_ns': 10_000},
                         'boottime': {'mono_before_ns': mono, 'clock_ns': mono + 2_000,
                                      'mono_after_ns': mono + 10_000, 'pair_width_ns': 10_000}}})
    return {'schema_version': 'wsl-clock-diagnostics.1', 'threshold_seconds': .1,
            'sample_interval_seconds': .05, 'requested_duration_seconds': .1,
            'platform': {'system': 'Linux', 'machine': 'x86_64',
                         'direct_syscall': {'status': 'available', 'number': 228,
                             'process_abi': {'pointer_bytes': 8, 'long_bytes': 8}}},
            'samples': rows}


class ClockDiagnosticTests(unittest.TestCase):
    def module(self):
        self.assertTrue(SOURCE.exists(), 'Clock diagnostics implementation is missing')
        spec = importlib.util.spec_from_file_location('clock_diagnostics_under_test', SOURCE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_stable_fixture_reports_actual_span_and_frequency(self):
        score = self.module().analyze_record(fixture())
        self.assertTrue(score['stable'])
        self.assertTrue(score['valid'])
        self.assertAlmostEqual(score['legacy']['actual_span_seconds'], .1)
        self.assertAlmostEqual(score['legacy']['observed_frequency_hz'], 20)
        self.assertEqual(score['legacy']['interval_count'], 2)
        self.assertEqual(score['vdso']['maximum_pair_width_ns'], 10_000)
        self.assertEqual(score['vdso']['maximum_drift_bound_ns'], 10_000)

    def test_200ms_first_step_remains_a_legacy_and_bracket_failure(self):
        record = fixture()
        for row in record['samples'][1:]:
            row['legacy']['wall'] += .2
            row['vdso']['wall_ns'] += 200_000_000
            row['syscall']['wall_ns'] += 200_000_000
        score = self.module().analyze_record(record)
        self.assertTrue(score['valid'])
        self.assertFalse(score['stable'])
        self.assertFalse(score['legacy']['passed'])
        self.assertAlmostEqual(score['legacy']['maximum_abs_jump_seconds'], .2)
        self.assertEqual(score['legacy']['worst_interval_index'], 1)
        self.assertEqual(score['vdso']['maximum_drift_bound_ns'], 200_010_000)
        self.assertEqual(score['vdso']['minimum_proven_drift_ns'], 199_990_000)

    def test_pair_delay_uncertainty_cannot_claim_stability(self):
        record = fixture()
        # Widely spaced monotonic brackets can contain a clock step; insufficient precision fails closed.
        record['samples'] = [record['samples'][0], copy.deepcopy(record['samples'][2])]
        record['samples'][1]['legacy'] = {'mono': 1.4, 'wall': 10.4}
        for name in ('vdso', 'syscall'):
            record['samples'][1][name] = {'mono_before_ns': 1_100_000_000,
                'wall_ns': 10_250_000_000, 'mono_after_ns': 1_400_000_000,
                'pair_width_ns': 300_000_000}
        score = self.module().analyze_record(record)
        self.assertTrue(score['legacy']['passed'])
        self.assertFalse(score['vdso']['passed'])
        self.assertFalse(score['stable'])
        self.assertEqual(score['vdso']['maximum_pair_width_ns'], 300_000_000)

    def test_legacy_failure_is_never_cleared_by_stable_brackets(self):
        record = fixture()
        record['samples'][1]['legacy']['wall'] += .2
        score = self.module().analyze_record(record)
        self.assertTrue(score['vdso']['passed'])
        self.assertFalse(score['legacy']['passed'])
        self.assertFalse(score['stable'])

    def test_empty_single_and_missing_samples_fail_closed(self):
        module = self.module()
        for samples in ([], fixture()['samples'][:1], None, 600):
            with self.subTest(samples=samples):
                record = fixture(); record['samples'] = samples
                score = module.analyze_record(record)
                self.assertFalse(score['valid']); self.assertFalse(score['stable'])

    def test_nan_inf_boolean_and_missing_legacy_value_fail_closed(self):
        module = self.module()
        for value in (float('nan'), float('inf'), True, None):
            with self.subTest(value=value):
                record = fixture(); record['samples'][1]['legacy']['wall'] = value
                self.assertFalse(module.analyze_record(record)['valid'])
        record = fixture(); del record['samples'][1]['legacy']['mono']
        self.assertFalse(module.analyze_record(record)['valid'])

    def test_monotonic_backward_and_equal_readings_fail_closed(self):
        module = self.module()
        for value in (.9, 1.0):
            with self.subTest(value=value):
                record = fixture(); record['samples'][1]['legacy']['mono'] = value
                self.assertFalse(module.analyze_record(record)['valid'])

    def test_realtime_backward_step_is_preserved_as_actual_failure(self):
        record = fixture(); record['samples'][1]['legacy']['wall'] = 9.8
        score = self.module().analyze_record(record)
        self.assertTrue(score['valid']); self.assertFalse(score['legacy']['passed'])
        self.assertAlmostEqual(score['legacy']['maximum_abs_jump_seconds'], .25)

    def test_bracket_reversal_forged_width_and_noninteger_ns_are_invalid(self):
        module = self.module()
        for field, value in (('mono_after_ns', 900_000_000), ('pair_width_ns', 0),
                             ('wall_ns', 10.0), ('wall_ns', True)):
            with self.subTest(field=field, value=value):
                record = fixture(); record['samples'][0]['vdso'][field] = value
                self.assertFalse(module.analyze_record(record)['valid'])

    def test_reference_backward_and_missing_reference_fail_closed(self):
        module = self.module()
        record = fixture(); record['samples'][1]['references']['monotonic_raw']['clock_ns'] = 1
        self.assertFalse(module.analyze_record(record)['valid'])
        record = fixture(); del record['samples'][1]['references']['boottime']
        self.assertFalse(module.analyze_record(record)['valid'])

    def test_syscall_disagreement_is_reported_and_fails_stability(self):
        record = fixture()
        for row in record['samples']:
            row['syscall']['wall_ns'] += 166_000_000
        score = self.module().analyze_record(record)
        self.assertTrue(score['legacy']['passed']); self.assertTrue(score['syscall']['passed'])
        self.assertFalse(score['stable'])
        self.assertEqual(score['vdso_syscall']['maximum_offset_gap_ns'], 165_990_000)

    def test_unsupported_syscall_is_explicit_missing_never_pass(self):
        record = fixture()
        record['platform']['direct_syscall'] = {'status': 'unsupported', 'reason': 'unknown_arch'}
        for row in record['samples']: row['syscall'] = None
        score = self.module().analyze_record(record)
        self.assertFalse(score['stable'])
        self.assertEqual(score['syscall']['status'], 'missing')
        self.assertFalse(score['syscall']['passed'])

    def test_missing_or_wrong_syscall_platform_binding_is_invalid(self):
        module = self.module()
        for mutation in ('number', 'machine', 'system', 'wrong_number', 'missing_abi', 'pointer_abi', 'long_abi'):
            record = fixture()
            if mutation == 'number': del record['platform']['direct_syscall']['number']
            elif mutation == 'wrong_number': record['platform']['direct_syscall']['number'] = 113
            elif mutation == 'missing_abi': del record['platform']['direct_syscall']['process_abi']
            elif mutation == 'pointer_abi': record['platform']['direct_syscall']['process_abi']['pointer_bytes'] = 4
            elif mutation == 'long_abi': record['platform']['direct_syscall']['process_abi']['long_bytes'] = 4
            else: del record['platform'][mutation]
            with self.subTest(mutation=mutation):
                self.assertFalse(module.analyze_record(record)['valid'])

    def test_short_coverage_cannot_claim_stability(self):
        record = fixture(); record['requested_duration_seconds'] = 90
        score = self.module().analyze_record(record)
        self.assertTrue(score['valid']); self.assertFalse(score['coverage_sufficient'])
        self.assertFalse(score['stable'])

    def test_unsupported_process_abi_never_loads_or_calls_syscall(self):
        module = self.module()
        for pointer_bytes, long_bytes in ((4, 8), (8, 4), (4, 4)):
            def size(kind):
                if kind is module.ctypes.c_void_p: return pointer_bytes
                if kind is module.ctypes.c_long: return long_bytes
                self.fail('Unexpected ABI size request')
            def forbidden_libc(*args, **kwargs):
                self.fail('Unsafe ABI reached syscall library loading')
            with self.subTest(pointer_bytes=pointer_bytes, long_bytes=long_bytes), \
                    patch.object(module.sys, 'platform', 'linux'), \
                    patch.object(module.platform, 'machine', return_value='x86_64'), \
                    patch.object(module.ctypes, 'sizeof', side_effect=size), \
                    patch.object(module.ctypes, 'CDLL', side_effect=forbidden_libc):
                direct = module._DirectClock()
                self.assertEqual(direct.capability['status'], 'unsupported')
                self.assertEqual(direct.capability['process_abi'],
                                 {'pointer_bytes': pointer_bytes, 'long_bytes': long_bytes})

    def test_threshold_and_cadence_cannot_be_forged(self):
        module = self.module()
        for key, value in (('threshold_seconds', .2), ('sample_interval_seconds', 0),
                           ('sample_interval_seconds', float('nan'))):
            record = fixture(); record[key] = value
            self.assertFalse(module.analyze_record(record)['valid'])

    def test_real_exclusive_writer_reader_retains_raw_array_and_first_step(self):
        module = self.module(); record = fixture()
        for row in record['samples'][1:]: row['legacy']['wall'] += .2
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / 'capture.json'
            module.write_capture(output, record)
            loaded = module.read_capture(output)
            self.assertEqual(loaded['samples'], record['samples'])
            self.assertFalse(loaded['assessment']['stable'])
            self.assertEqual(loaded['assessment']['legacy']['worst_interval_index'], 1)
            before = output.read_bytes()
            with self.assertRaises(FileExistsError): module.write_capture(output, fixture())
            self.assertEqual(output.read_bytes(), before)

    def test_reader_recomputes_and_rejects_forged_pass(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / 'capture.json'
            module.write_capture(output, fixture())
            record = json.loads(output.read_text(encoding='utf-8'))
            record['samples'][1]['legacy']['wall'] += .2
            output.write_text(json.dumps(record), encoding='utf-8')
            with self.assertRaises(ValueError): module.read_capture(output)

    def test_invalid_data_writer_refuses_to_create_output(self):
        module = self.module(); record = fixture()
        record['samples'][1]['legacy']['wall'] = float('nan')
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / 'capture.json'
            with self.assertRaises(ValueError): module.write_capture(output, record)
            self.assertFalse(output.exists())

    def test_cli_requires_explicit_output_without_sampling(self):
        self.module()
        result = subprocess.run([sys.executable, '-B', str(SOURCE)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('--output', result.stderr)

    def test_import_has_no_platform_syscall_side_effect(self):
        self.module()
        result = subprocess.run([sys.executable, '-B', '-c',
            'import ctypes; ctypes.CDLL=lambda *a,**k: (_ for _ in ()).throw(AssertionError("import syscall"));'
            'import runpy; runpy.run_path(' + repr(str(SOURCE)) + ')'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux sampling runtime required')
    def test_stalled_clock_collection_has_a_finite_sample_limit(self):
        module = self.module()
        # The low-level read boundary is replaced to reproduce a stalled clock without changing the OS.
        row = fixture()['samples'][0]
        reads = 0
        def stalled_read(direct):
            nonlocal reads
            reads += 1
            self.assertLessEqual(reads, 4, 'Collector exceeded finite read budget on a stalled clock')
            return copy.deepcopy(row)
        with patch.object(module, '_sample', side_effect=stalled_read), \
                patch.object(module.time, 'sleep'):
            record = module.collect(duration_seconds=.01, interval_seconds=.005)
        self.assertEqual(len(record['samples']), 4)
        self.assertEqual(record['collection_status'], 'sample_limit_reached')
        self.assertFalse(module.analyze_record(record)['stable'])

    def test_unbounded_sample_density_is_rejected_before_any_clock_reads(self):
        module = self.module()
        def forbidden_read(direct):
            self.fail('Excessive sampling request reached real clock read boundary')
        with patch.object(module, '_sample', side_effect=forbidden_read), self.assertRaises(ValueError):
            module.collect(duration_seconds=600, interval_seconds=.000001)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux clock sampling is explicitly unsupported here')
    def test_short_real_linux_capture_roundtrips_all_read_paths(self):
        module = self.module()
        record = module.collect(duration_seconds=.02, interval_seconds=.005)
        self.assertGreaterEqual(len(record['samples']), 2)
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / 'live.json'
            module.write_capture(output, record)
            loaded = module.read_capture(output)
        self.assertTrue(loaded['assessment']['valid'])
        self.assertEqual(loaded['platform']['direct_syscall']['status'], 'available')
        self.assertEqual(loaded['platform']['direct_syscall']['process_abi'],
                         {'pointer_bytes': 8, 'long_bytes': 8})
        self.assertIsInstance(loaded['samples'][0]['syscall']['wall_ns'], int)
        self.assertIn('boottime', loaded['samples'][0]['references'])


if __name__ == '__main__': unittest.main()
