"""Replay observed discovery/log evidence through native tools and the real planner.

Only model transport is scripted; no HTTP, builds or historical state writes.
The 39/97 paths and numbered logs are from the 2026-10-13 failed discovery receipts.
"""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.budget import CaseBudget, Ledger
from src.common import AgentError, digest
from src.context_manager import ContextManager
from src.diagnosis import Diagnosis
from src.providers import Provider
from src.repair_workflow import RepairWorkflow
from src.request_planner import RequestPlanner
from src.tool_registry import specs
from src.tests import test_runtime as runtime_fixture


OBSERVED_PATHS = ['input/.pc/.quilt_patches', 'input/.pc/.quilt_series', 'input/.pc/.version', 'input/.pc/applied-patches', 'input/.pc/unforce-cxxflags.patch/CMakeLists.txt', 'input/AUTHORS.txt', 'input/CMakeLists.txt', 'input/COPYING.txt', 'input/ChangeLog', 'input/Doxyfile', 'input/INSTALL.txt', 'input/bpp-raa.spec', 'input/debian/changelog', 'input/debian/control', 'input/debian/copyright', 'input/debian/libbpp-raa4.symbols.amd64', 'input/debian/patches/series', 'input/debian/patches/unforce-cxxflags.patch', 'input/debian/rules', 'input/debian/salsa-ci.yml', 'input/debian/source/format', 'input/debian/upstream/metadata', 'input/debian/watch', 'input/package.cmake.in', 'input/src/Bpp/Raa/RAA.cpp', 'input/src/Bpp/Raa/RAA.h', 'input/src/Bpp/Raa/RAA_acnuc.c', 'input/src/Bpp/Raa/RAA_acnuc.h', 'input/src/Bpp/Raa/RaaList.cpp', 'input/src/Bpp/Raa/RaaList.h', 'input/src/Bpp/Raa/RaaSeqAttributes.h', 'input/src/Bpp/Raa/RaaSpeciesTree.cpp', 'input/src/Bpp/Raa/RaaSpeciesTree.h', 'input/src/Bpp/Raa/md5.c', 'input/src/Bpp/Raa/misc_acnuc.c', 'input/src/Bpp/Raa/parser.c', 'input/src/Bpp/Raa/parser.h', 'input/src/Bpp/Raa/zsockr.c', 'input/src/CMakeLists.txt']

OBSERVED_LOG = "1039:    dh_compress\n1040:    dh_fixperms\n1041:    dh_missing\n1042:    dh_dwz -a\n1043:    dh_strip -a\n1044: e2c3d56dbd453de1b102ba3dbc110cd39c3160cc\n1045:    dh_makeshlibs -a\n1046: dpkg-gensymbols: warning: some new symbols appeared in the symbols file: see diff output below\n1047: dpkg-gensymbols: error: some symbols or patterns disappeared in the symbols file: see diff output below\n1048: dpkg-gensymbols: warning: debian/libbpp-raa4/DEBIAN/symbols doesn't match completely debian/libbpp-raa4.symbols.amd64\n1049: --- debian/libbpp-raa4.symbols.amd64 (libbpp-raa4_2.4.1-5_amd64)\n1050: +++ dpkg-gensymbolsiU86Od\t2021-10-31 12:14:17.308929071 +0000\n1051: @@ -17,7 +17,7 @@\n1052:   _ZN3bpp17AlphabetExceptionD0Ev@Base 2.4.1\n1053:   _ZN3bpp17AlphabetExceptionD1Ev@Base 2.4.1\n1054:   _ZN3bpp17AlphabetExceptionD2Ev@Base 2.4.1\n1055: - _ZN3bpp20AbstractCoreSequence11setCommentsERKSt6vectorINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS7_EE@Base 2.4.1\n1056: +#MISSING: 2.4.1-5# _ZN3bpp20AbstractCoreSequence11setCommentsERKSt6vectorINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS7_EE@Base 2.4.1\n1057:   _ZN3bpp3RAA10deleteListEPNS_7RaaListE@Base 2.4.1\n1058:   _ZN3bpp3RAA10getSeqFragERKNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEEiiRS6_@Base 2.4.1\n1059:   _ZN3bpp3RAA10getSeqFragEiiiRNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEE@Base 2.4.1\n1060: @@ -74,15 +74,17 @@\n1061:   _ZNK3bpp17AlphabetException11getAlphabetEv@Base 2.4.1\n1062:   _ZNSt12_Vector_baseINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS5_EED1Ev@Base 2.4.1\n1063:   _ZNSt12_Vector_baseINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS5_EED2Ev@Base 2.4.1\n1064: - _ZNSt6vectorINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS5_EE12emplace_backIJS5_EEEvDpOT_@Base 2.4.1\n1065: +#MISSING: 2.4.1-5# _ZNSt6vectorINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS5_EE12emplace_backIJS5_EEEvDpOT_@Base 2.4.1\n1066:   _ZNSt6vectorINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS5_EE17_M_default_appendEm@Base 2.4.1\n1067:   _ZNSt6vectorINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS5_EE17_M_realloc_insertIJS5_EEEvN9__gnu_cxx17__normal_iteratorIPS5_S7_EEDpOT_@Base 2.4.1\n1068:   _ZNSt6vectorINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS5_EED1Ev@Base 2.4.1\n1069:   _ZNSt6vectorINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS5_EED2Ev@Base 2.4.1\n1070: - _ZNSt6vectorINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS5_EEaSERKS7_@Base 2.4.1\n1071: +#MISSING: 2.4.1-5# _ZNSt6vectorINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS5_EEaSERKS7_@Base 2.4.1\n1072: + _ZNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEC1IS3_EEPKcRKS3_@Base 2.4.1-5\n1073: + _ZNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEC2IS3_EEPKcRKS3_@Base 2.4.1-5\n1074:   _ZTINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEE@Base 2.4.1\n1075:   _ZTSNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEE@Base 2.4.1\n1076: - _ZTv0_n72_N3bpp20AbstractCoreSequence11setCommentsERKSt6vectorINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS7_EE@Base 2.4.1\n1077: +#MISSING: 2.4.1-5# _ZTv0_n72_N3bpp20AbstractCoreSequence11setCommentsERKSt6vectorINSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEESaIS7_EE@Base 2.4.1\n1078:   ajout_reponse@Base 2.4.1\n1079:   aminoacids@Base 2.4.1\n1080:   atoi_u@Base 2.4.1\n1081: dh_makeshlibs: error: failing due to earlier errors\n1082: make: *** [debian/rules:8: binary] Error 25\n1083: dpkg-buildpackage: error: debian/rules binary subprocess returned exit status 2\n1084: --------------------------------------------------------------------------------\n1085: Build finished at 2021-10-31T12:14:17Z\n1086: \n1087: Finished\n1088: --------\n1089: \n1090: \n1091: +------------------------------------------------------------------------------+\n1092: | Cleanup                                                                      |\n1093: +------------------------------------------------------------------------------+\n1094: \n1095: Purging /<<BUILDDIR>>\n1096: Not removing build depends: as requested\n1097: E: Build failure (dpkg-buildpackage died)\n1098: \n"

OBSERVED_CANDIDATES = [{'line': 1047, 'text': 'dpkg-gensymbols: error: some symbols or patterns disappeared in the symbols file: see diff output below', 'stage': 'test', 'score': 85}, {'line': 1081, 'text': 'dh_makeshlibs: error: failing due to earlier errors', 'stage': 'test', 'score': 85}, {'line': 817, 'text': 'dpkg-source: warning: failed to verify signature on ./libbpp-raa_2.4.1-5.dsc', 'stage': 'compile', 'score': 35}]


OBSERVED_97_PATHS = ['input/.pc/.quilt_patches', 'input/.pc/.quilt_series', 'input/.pc/.version', 'input/.pc/applied-patches', 'input/ChangeLog', 'input/DESCRIPTION', 'input/MD5', 'input/NAMESPACE', 'input/R/AES.R', 'input/R/digest.R', 'input/R/digest2int.R', 'input/R/hmac.R', 'input/R/init.R', 'input/R/sha1.R', 'input/R/vdigest.R', 'input/R/zzz.R', 'input/README.md', 'input/build/vignette.rds', 'input/cleanup', 'input/debian/changelog', 'input/debian/control', 'input/debian/copyright', 'input/debian/overrides', 'input/debian/rules', 'input/debian/source.lintian-overrides', 'input/debian/source/format', 'input/debian/watch', 'input/demo/00Index', 'input/demo/vectorised.R', 'input/inst/GPL-2', 'input/inst/doc/sha1.R', 'input/inst/doc/sha1.html', 'input/inst/doc/sha1.md', 'input/inst/include/pmurhashAPI.h', 'input/inst/tinytest/test_aes.R', 'input/inst/tinytest/test_blake3.R', 'input/inst/tinytest/test_crc32.R', 'input/inst/tinytest/test_digest.R', 'input/inst/tinytest/test_digest2int.R', 'input/inst/tinytest/test_encoding.R', 'input/inst/tinytest/test_hmac.R', 'input/inst/tinytest/test_misc.R', 'input/inst/tinytest/test_new_matrix_behaviour.R', 'input/inst/tinytest/test_num2hex.R', 'input/inst/tinytest/test_raw.R', 'input/inst/tinytest/test_sha1.R', 'input/man/AES.Rd', 'input/man/digest.Rd', 'input/man/digest2int.Rd', 'input/man/hmac.Rd', 'input/man/makeRaw.Rd', 'input/man/sha1.Rd', 'input/man/vdigest.Rd', 'input/src/Makevars', 'input/src/Makevars.win', 'input/src/SpookyV2.cpp', 'input/src/SpookyV2.h', 'input/src/aes.c', 'input/src/aes.h', 'input/src/blake3.c', 'input/src/blake3.h', 'input/src/blake3_dispatch.c', 'input/src/blake3_impl.h', 'input/src/blake3_portable.c', 'input/src/crc32.c', 'input/src/crc32.h', 'input/src/crc32c.cpp', 'input/src/crc32c.h', 'input/src/crc32c/crc32c_config.h', 'input/src/crc32c/crc32c_internal.h', 'input/src/crc32c/crc32c_prefetch.h', 'input/src/crc32c/crc32c_read_le.h', 'input/src/crc32c/crc32c_round_up.h', 'input/src/crc32c_portable.cpp', 'input/src/digest.c', 'input/src/digest2int.c', 'input/src/init.c', 'input/src/md5.c', 'input/src/md5.h', 'input/src/pmurhash.c', 'input/src/pmurhash.h', 'input/src/raes.c', 'input/src/sha1.c', 'input/src/sha1.h', 'input/src/sha2.c', 'input/src/sha2.h', 'input/src/sha256.c', 'input/src/sha256.h', 'input/src/spooky_serialize.cpp', 'input/src/xxhash.c', 'input/src/xxhash.h', 'input/src/zconf.h', 'input/src/zlib.h', 'input/src/zutil.h', 'input/tests/tinytest.R', 'input/vignettes/sha1.md', 'input/vignettes/water.css']

OBSERVED_97_LOG = '1988:       |           ^~~~~~~~~\n1989: gcc -I"/usr/share/R/include" -DNDEBUG -I.      -fPIC  -g -O2 -ffile-prefix-map=/build/r-base-uvItAp/r-base-4.3.1=. -fstack-protector-strong -Wformat -Werror=format-security -fdebug-prefix-map=/build/r-base-uvItAp/r-base-4.3.1=/usr/src/r-base-4.3.1-1 -Wdate-time -D_FORTIFY_SOURCE=2  -c blake3_dispatch.c -o blake3_dispatch.o\n1990: gcc -I"/usr/share/R/include" -DNDEBUG -I.      -fPIC  -g -O2 -ffile-prefix-map=/build/r-base-uvItAp/r-base-4.3.1=. -fstack-protector-strong -Wformat -Werror=format-security -fdebug-prefix-map=/build/r-base-uvItAp/r-base-4.3.1=/usr/src/r-base-4.3.1-1 -Wdate-time -D_FORTIFY_SOURCE=2  -c blake3_portable.c -o blake3_portable.o\n1991: gcc -I"/usr/share/R/include" -DNDEBUG -I.      -fPIC  -g -O2 -ffile-prefix-map=/build/r-base-uvItAp/r-base-4.3.1=. -fstack-protector-strong -Wformat -Werror=format-security -fdebug-prefix-map=/build/r-base-uvItAp/r-base-4.3.1=/usr/src/r-base-4.3.1-1 -Wdate-time -D_FORTIFY_SOURCE=2  -c crc32.c -o crc32.o\n1992: g++ -std=gnu++17 -I"/usr/share/R/include" -DNDEBUG -I.      -fPIC  -g -O2 -ffile-prefix-map=/build/r-base-uvItAp/r-base-4.3.1=. -fstack-protector-strong -Wformat -Werror=format-security -fdebug-prefix-map=/build/r-base-uvItAp/r-base-4.3.1=/usr/src/r-base-4.3.1-1 -Wdate-time -D_FORTIFY_SOURCE=2  -c crc32c.cpp -o crc32c.o\n1993: g++ -std=gnu++17 -I"/usr/share/R/include" -DNDEBUG -I.      -fPIC  -g -O2 -ffile-prefix-map=/build/r-base-uvItAp/r-base-4.3.1=. -fstack-protector-strong -Wformat -Werror=format-security -fdebug-prefix-map=/build/r-base-uvItAp/r-base-4.3.1=/usr/src/r-base-4.3.1-1 -Wdate-time -D_FORTIFY_SOURCE=2  -c crc32c_portable.cpp -o crc32c_portable.o\n1994: In file included from crc32c_portable.cpp:10:\n1995: crc32c/crc32c_prefetch.h:18:10: fatal error: xmmintrin.h: No such file or directory\n1996:    18 | #include <xmmintrin.h>\n1997:       |          ^~~~~~~~~~~~~\n1998: compilation terminated.\n1999: make[2]: *** [/usr/lib/R/etc/Makeconf:200: crc32c_portable.o] Error 1\n2000: make[2]: Leaving directory \'/<<PKGBUILDDIR>>/src\'\n2001: make[2]: Entering directory \'/<<PKGBUILDDIR>>/src\'\n2002: make[2]: Leaving directory \'/<<PKGBUILDDIR>>/src\'\n2003: ERROR: compilation failed for package ‘digest’\n2004: * removing ‘/<<PKGBUILDDIR>>/debian/r-cran-digest/usr/lib/R/site-library/digest’\n2005: dh_auto_install: error: R CMD INSTALL -l /<<PKGBUILDDIR>>/debian/r-cran-digest/usr/lib/R/site-library --clean . "--built-timestamp=\'Tue, 27 Jun 2023 16:19:01 -0500\'" returned exit code 1\n2006: make[1]: *** [debian/rules:10: override_dh_auto_install] Error 25\n2007: make[1]: Leaving directory \'/<<PKGBUILDDIR>>\'\n2008: make: *** [debian/rules:7: binary-arch] Error 2\n2009: dpkg-buildpackage: error: fakeroot debian/rules binary-arch subprocess returned exit status 2\n'

OBSERVED_97_SUMMARY = {'total_lines': 2050, 'candidates': [{'line': 1995, 'text': 'crc32c/crc32c_prefetch.h:18:10: fatal error: xmmintrin.h: No such file or directory', 'stage': 'compile', 'score': 85}, {'line': 2003, 'text': 'ERROR: compilation failed for package ‘digest’', 'stage': 'compile', 'score': 85}, {'line': 2023, 'text': 'E: Build failure (dpkg-buildpackage died)', 'stage': 'compile', 'score': 35}], 'head': [[1, 'https://launchpad.net/ubuntu/+source/r-cran-digest/0.6.32-1/+build/26345739'], [2, 'RUN: /usr/share/launchpad-buildd/bin/builder-prep '], [3, 'Kernel version: Linux bos02-arm64-056 5.4.0-153-generic #170-Ubuntu SMP Fri Jun 16 13:46:00 UTC 2023 aarch64'], [4, 'Buildd toolchain package versions: launchpad-buildd_234~642~ubuntu20.04.1 python3-lpbuildd_234~642~ubuntu20.04.1 sbuild_0.79.0-1ubuntu1 git-build-recipe_0.3.6 git_1:2.25.1-1ubuntu3.11 dpkg-dev_1.19.7ubuntu3.2 python3-debian_0.1.36ubuntu1.'], [5, 'Syncing the system clock with the buildd NTP service...'], [6, ' 2 Jul 11:35:39 ntpdate[1838]: adjust time server 10.211.37.1 offset -0.000482 sec'], [7, 'RUN: /usr/share/launchpad-buildd/bin/in-target unpack-chroot --backend=chroot --series=mantic --arch=arm64 PACKAGEBUILD-26345739 --image-type chroot /home/buildd/filecache-default/f16216f5497f1f0724e8a3a0f3bd4b5063e2189b'], [8, 'Creating target for build PACKAGEBUILD-26345739']], 'tail': [[2043, 'Status: attempted'], [2044, 'Version: 0.6.32-1'], [2045, '--------------------------------------------------------------------------------'], [2046, 'Finished at 2023-07-02T11:36:48Z'], [2047, 'Build needed 00:00:27, 956k disk space'], [2048, 'E: Build failure (dpkg-buildpackage died)'], [2049, 'RUN: /usr/share/launchpad-buildd/bin/in-target scan-for-processes --backend=chroot --series=mantic --arch=arm64 PACKAGEBUILD-26345739'], [2050, 'Scanning for processes to kill in build PACKAGEBUILD-26345739']]}


class DevelopmentContextVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.provider = Provider('https://example.test/v1', 'synthetic-key', 'synthetic',
            provider_id='deepseek', protocol='responses', mode='native',
            parameters={}, tool_specs=specs())
        self.context = ContextManager({'allowed_prefix': 'input',
            'failure_summary': {'total_lines': 1125, 'candidates': deepcopy(OBSERVED_CANDIDATES)},
            'log_windows': []}, digest(OBSERVED_LOG.encode()), {}, {'modified_paths': []})
        self.workflow = RepairWorkflow()
        self.budget = CaseBudget()
        self.ledger = Ledger(Path(self.temp.name) / 'ledger.json')
        self.attempt = 0

    def observe(self, name, args, receipt):
        self.attempt += 1
        batch = self.provider.parse({'status': 'completed', 'output': [
            {'type': 'function_call', 'call_id': 'call-' + str(self.attempt),
             'name': name, 'arguments': json.dumps(args)}]})
        self.assertIsNone(batch.error)
        decision = batch.calls[0].decision
        displayed, novelty = self.context.observe(name, decision, receipt)
        self.workflow.observe(decision, displayed, novelty, self.attempt,
                              self.budget.summary(), self.context)
        self.context.append(self.provider, batch, [receipt], [displayed])
        self.context.workflow = self.workflow.state()
        return displayed

    def discover(self, paths):
        files = [{'path': path, 'sha256': digest(path.encode())} for path in paths]
        self.context.sync({x['path']: x['sha256'] for x in files})
        self.observe('list_files', {}, {'ok': True, 'files': files, 'offset': 0,
            'total': len(files), 'next_offset': len(files), 'complete': True})

    def log(self, text=OBSERVED_LOG, start=1039):
        return self.observe('read_log_window', {'start': start, 'count': 60},
            {'ok': True, 'kind': 'log', 'line_start': start, 'text': text})

    def wire(self, byte_limit=None):
        original = ContextManager.rebuild
        def level_two(context, level, budget):
            budget = dict(budget)
            if byte_limit is not None:
                budget['context_history_byte_limit'] = byte_limit
            return original(context, 2, budget)
        # Force the production planner's real compaction branch, leaving native
        # parsing, workflow observation, rebuild and wire serialization intact.
        with patch.object(ContextManager, 'rebuild', level_two):
            plan = RequestPlanner(4096).plan(self.provider, '', self.context,
                self.budget, self.ledger, stage='case1', input_price=2,
                output_price=8, pricing_basis='offline', remaining_calls=8,
                workflow=self.workflow)
        self.assertIsNone(plan.code)
        self.assertEqual(plan.metrics['level'], 2)
        body = json.loads(plan.body)
        return json.loads(body['input'][0]['content']), body

    def test_actual_39_path_receipt_keeps_error_references_in_level_two_wire(self):
        self.discover(OBSERVED_PATHS)
        self.log()
        facts, _ = self.wire()
        paths = facts.get('discovered_file_paths', [])
        self.assertIn('input/debian/libbpp-raa4.symbols.amd64', paths)
        self.assertIn('input/debian/rules', paths)
        self.assertFalse(any('/.pc/' in path for path in paths))

    def test_actual_97_path_receipt_keeps_deep_header_and_latest_fatal_line(self):
        self.context.initial['failure_summary'] = deepcopy(OBSERVED_97_SUMMARY)
        self.context.log_sha256 = digest(OBSERVED_97_LOG.encode())
        self.discover(list(reversed(OBSERVED_97_PATHS)))
        self.log(OBSERVED_97_LOG, start=1988)
        facts, _ = self.wire(4000)
        self.assertIn('input/src/crc32c/crc32c_prefetch.h', facts['discovered_file_paths'])
        self.assertIn('input/debian/rules', facts['discovered_file_paths'])
        logs = ''.join(window['text'] for window in facts['initial']['log_windows'])
        self.assertIn('1995: crc32c/crc32c_prefetch.h:18:10: fatal error: xmmintrin.h: No such file or directory', logs)
        self.assertIn(1995, self.context.visible_log_lines)

    def test_renamed_reordered_97_paths_keep_latest_causal_text_under_pressure(self):
        paths = [path.replace('libbpp-raa4.symbols.amd64', 'zeta-contract.abi')
                 .replace('debian/rules', 'packaging/zeta-build.recipe') for path in OBSERVED_PATHS]
        paths += [f'input/.pc/archive{i:02}/copy.c' for i in range(58)]
        self.discover(list(reversed(paths)))
        self.log(OBSERVED_LOG.replace('libbpp-raa4.symbols.amd64', 'zeta-contract.abi')
                 .replace('debian/rules', 'packaging/zeta-build.recipe'))
        facts, _ = self.wire(3600)
        self.assertIn('input/debian/zeta-contract.abi', facts.get('discovered_file_paths', []))
        self.assertIn('input/packaging/zeta-build.recipe', facts.get('discovered_file_paths', []))
        self.assertEqual(facts['omitted_discovered_file_paths'],
                         97 - len(facts['discovered_file_paths']))
        logs = ''.join(window['text'] for window in facts['initial']['log_windows'])
        self.assertIn('1047: dpkg-gensymbols: error:', logs)
        self.assertIn('1048: dpkg-gensymbols: warning:', logs)
        self.assertIn('1082: make: *** [packaging/zeta-build.recipe:8: binary] Error 25', logs)
        visible = self.context.visible_log_lines
        self.assertIn(1048, visible)
        self.assertNotIn(1095, visible)
        # A range receipt is not a reason to suppress genuinely omitted text.
        narrow = self.observe('read_log_window', {'start': 1095, 'count': 1},
            {'ok': True, 'kind': 'log', 'line_start': 1095, 'text': '1095: Purging /<<BUILDDIR>>\n'})
        self.assertEqual(narrow['text'], '1095: Purging /<<BUILDDIR>>\n')
        self.assertTrue(narrow['rehydration'])

    def test_overlapping_observed_windows_do_not_repeat_key_log_text(self):
        self.discover(OBSERVED_PATHS)
        self.log()
        lines = [line for line in OBSERVED_LOG.splitlines(keepends=True)
                 if 1045 <= int(line.split(':', 1)[0]) <= 1083]
        self.log(''.join(lines), start=1045)
        facts, _ = self.wire(3600)
        visible = ''.join(window['text'] for window in facts['initial']['log_windows'])
        self.assertEqual(visible.count('1048: dpkg-gensymbols: warning:'), 1)
        self.assertIn(1048, self.context.visible_log_lines)

    def test_registered_gap_and_cited_original_survive_optional_metadata(self):
        paths = ['input/zeta-target.c'] + [f'input/.pc/archive{i}/copy.c' for i in range(40)]
        self.discover(paths)
        self.log()
        path, text = 'input/zeta-target.c', 'int interface = 1;\n'
        version = digest(text.encode())
        self.context.current_versions[path] = version
        self.observe('read_file', {'path': path}, {'ok': True, 'path': path,
            'sha256': version, 'offset': 0, 'content': text, 'total': len(text)})
        data = {'stage': 'package', 'log_lines': [1048],
            'hypothesis': 'The observed source selects an incompatible contract.',
            'supporting_evidence': ['log line 1048 names the mismatching contract'],
            'opposing_evidence': [], 'missing_information': ['Inspect remaining contract'],
            'next_step': 'Read the registered contract gap', 'hypothesis_status': 'suspected',
            'next_action': 'fill_gap', 'source_evidence': [{'path': path, 'sha256': version,
                'offset': 0, 'end_offset': len(text)}],
            'gaps': [{'id': 'contract-gap', 'question': 'Does the contract select the same interface?',
                'target': {'tool': 'read_file', 'path': path, 'offset': 0, 'limit': len(text)},
                'expected_discriminator': 'The current interface declaration', 'status': 'open'}]}
        record = Diagnosis({'total_lines': 1125}, {}).record(data, self.context.current_versions)
        self.workflow.record(record, self.context)
        self.observe('record_diagnosis', {'diagnosis': data}, {'ok': True, **record})
        facts, _ = self.wire(3200)
        self.assertEqual(facts['repair_workflow']['gaps_ref'], 'current_diagnosis.gaps')
        self.assertNotIn('gaps', facts['repair_workflow'])
        self.assertEqual(facts['current_diagnosis']['gaps'], data['gaps'])
        self.assertEqual(self.workflow.gaps, data['gaps'])
        self.assertEqual(self.context.workflow['gaps'], data['gaps'])
        self.assertIn(path, facts.get('discovered_file_paths', []))
        self.assertEqual(facts['sources'][path]['sha256'], version)
        self.assertEqual(facts['sources'][path]['fragments'][0]['content'], text)
        self.context.require_visible_diagnosis(data)

    def test_candidate_line_without_text_cannot_supply_visible_log_evidence(self):
        self.context.initial['failure_summary']['candidates'] = [{'line': 42, 'stage': 'compile'}]
        self.wire(1000)
        self.assertNotIn(42, self.context.visible_log_lines)
        with self.assertRaisesRegex(AgentError, 'log_reference_not_model_visible'):
            self.context.require_visible_diagnosis({'log_lines': [42]})

    def failure_group(self):
        batch = self.provider.parse({'status': 'completed', 'output': [
            {'type': 'function_call', 'call_id': 'failure-finish', 'name': 'finish', 'arguments': '{}'},
            {'type': 'function_call', 'call_id': 'failure-read', 'name': 'read_file',
             'arguments': '{"path":"input/main.c"}'}]})
        receipts = [{'ok': False, 'error': 'conflicting_tool_batch',
                     'suggested_next_action': 'Submit one declared action alone.'} for _ in batch.calls]
        self.context.append(self.provider, batch, receipts, receipts)

    def test_natural_budget_pressure_retains_complete_bounded_failure_group(self):
        self.failure_group()
        options = dict(stage='case1',input_price=2,output_price=8,
            pricing_basis='offline',remaining_calls=8)
        # Calibrate pressure from the current actual serialized request pair.
        # A shorter lawful finish prompt can make the old fixed room sufficient
        # at level 1. Remove one conservative framing allowance from the roomy
        # pair instead; no level is mocked and the real planner must save space.
        roomy = RequestPlanner(4096).plan(self.provider,'',self.context,self.budget,self.ledger,**options)
        pressure = roomy.metrics['finish_capacity']['normal_and_finish_reserved_tokens'] - 512
        self.budget = CaseBudget(token_limit=pressure)
        plan = RequestPlanner(4096).plan(self.provider, '', self.context, self.budget, self.ledger,
            **options)
        self.assertIsNone(plan.code)
        self.assertEqual(plan.metrics['level'], 2)
        self.assertTrue(plan.metrics['retained_recent_failure_group'])
        finish_reserve = plan.metrics['finish_capacity']['finish_request_reserved_tokens']
        expanded = [step for step in plan.metrics['adjustments'] if step['level'] < 2]
        self.assertTrue(expanded)
        self.assertTrue(all(step['reserved_tokens'] + finish_reserve > pressure for step in expanded))
        self.assertLessEqual(plan.metrics['finish_capacity']['normal_and_finish_reserved_tokens'],pressure)
        calls = [item['call_id'] for item in plan.history if item.get('type') == 'function_call']
        outputs = [item['call_id'] for item in plan.history if item.get('type') == 'function_call_output']
        self.assertCountEqual(calls, ['failure-finish', 'failure-read'])
        self.assertCountEqual(calls, outputs)
        wire = json.loads(plan.body)['input']
        self.assertCountEqual([item['call_id'] for item in wire if item.get('type') == 'function_call'],calls)
        self.assertCountEqual([item['call_id'] for item in wire if item.get('type') == 'function_call_output'],outputs)
        self.assertEqual(plan.metrics['body_sha256'],digest(plan.body))
        self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 512 + plan.max_output)

    def test_tight_history_omits_whole_failure_group_but_preserves_structured_feedback(self):
        self.failure_group()
        history, _ = self.context.rebuild(2, {'remaining_calls': 8, 'context_history_byte_limit': 1})
        self.assertEqual(len(history), 1)
        facts = json.loads(history[0]['content'])
        self.assertTrue(all(item['error'] == 'conflicting_tool_batch' for item in facts['latest_tool_receipts']))
        self.assertEqual(len(self.context.audit), 5)

    def test_successful_small_group_is_supplied_by_facts_without_native_duplicates(self):
        path, text = 'input/main.c', 'int interface = 1;\n'
        version = digest(text.encode())
        self.context.sync({path: version})
        self.observe('read_file', {'path': path}, {'ok': True, 'path': path, 'sha256': version,
            'offset': 0, 'content': text, 'total': len(text)})
        history, _ = self.context.rebuild(2, {'remaining_calls': 8, 'context_history_byte_limit': 20000})
        self.assertEqual(len(history), 1)
        self.assertIn(text.strip(), history[0]['content'])

    def test_assistant_json_body_does_not_turn_success_into_failure_receipt(self):
        batch = self.provider.parse({'status': 'completed', 'output': [
            {'type': 'message', 'id': 'narration', 'role': 'assistant', 'content': [
                {'type': 'output_text', 'text': '{"ok":false,"error":"body_claim"}'}]},
            {'type': 'function_call', 'call_id': 'success', 'name': 'list_files', 'arguments': '{}'}]})
        receipt = {'ok': True, 'files': [], 'total': 0, 'complete': True}
        self.context.append(self.provider, batch, [receipt], [receipt])
        history, _ = self.context.rebuild(2, {'remaining_calls': 8, 'context_history_byte_limit': 20000})
        self.assertEqual(len(history), 1)

    def test_latest_large_read_cannot_erase_small_log_referenced_original(self):
        self.discover(OBSERVED_PATHS + ['input/noise.c'])
        self.log()
        path, text = 'input/debian/rules', 'invoke --unsupported-flag\n'
        version = digest(text.encode())
        self.context.current_versions[path] = version
        self.observe('read_file', {'path': path}, {'ok': True, 'path': path,
            'sha256': version, 'offset': 0, 'content': text, 'total': len(text)})
        noise = 'irrelevant source\n' * 1000
        noise_version = digest(noise.encode())
        self.context.current_versions['input/noise.c'] = noise_version
        self.observe('read_file', {'path': 'input/noise.c'}, {'ok': True,
            'path': 'input/noise.c', 'sha256': noise_version, 'offset': 0,
            'content': noise, 'total': len(noise)})
        facts, _ = self.wire(3000)
        self.assertEqual(facts['sources'][path]['sha256'], version)
        self.assertEqual(''.join(piece['content'] for piece in facts['sources'][path]['fragments']), text)
        self.context.require_visible_edit([{'kind': 'edit', 'path': path,
            'expected_sha256': version, 'old_text': 'invoke --unsupported-flag'}])

    def test_changed_source_never_reuses_visible_old_original(self):
        path, old = 'input/source.c', 'int interface = 1;\n'
        version = digest(old.encode())
        self.context.sync({path: version})
        self.observe('read_file', {'path': path}, {'ok': True, 'path': path,
            'sha256': version, 'offset': 0, 'content': old, 'total': len(old)})
        self.wire()
        updated = 'int interface = 2;\n'
        self.context.sync({path: digest(updated.encode())})
        facts, _ = self.wire()
        self.assertNotIn(path, facts['sources'])
        self.assertFalse(self.workflow.redundant_candidate_read(
            {'action': 'read_file', 'path': path, 'offset': 0, 'limit': len(old)}, self.context))
        self.assertIsNone(self.workflow.request_action_scope(self.context))
        self.assertIsNone(self.workflow.guard({'action': 'read_file', 'path': path}, self.context))
        shown = self.observe('read_file', {'path': path}, {'ok': True, 'path': path,
            'sha256': digest(updated.encode()), 'offset': 0, 'content': updated, 'total': len(updated)})
        self.assertEqual(shown['content'], updated)
        self.assertNotIn('cached', shown)

    def test_unseen_required_original_stays_unusable_and_recovery_can_read(self):
        path, text = 'input/long-source.c', 'x' * 4000 + 'int interface = 1;\n'
        version = digest(text.encode())
        self.context.sync({path: version})
        # The observed prefix cannot provide an unseen candidate tail.
        self.observe('read_file', {'path': path}, {'ok': True, 'path': path,
            'sha256': version, 'offset': 0, 'content': text[:3000], 'total': len(text)})
        self.context.diagnosis['candidate_plan'] = {'changes': [{'path': path,
            'sha256': version, 'kind': 'edit', 'old_text': 'int interface = 1;'}]}
        self.wire(1200)
        with self.assertRaisesRegex(AgentError, 'context omits edit source'):
            self.context.require_visible_edit([{'kind': 'edit', 'path': path,
                'expected_sha256': version, 'old_text': 'int interface = 1;'}])
        self.workflow.pending_recovery.add(path)
        decision = {'action': 'read_file', 'path': path, 'offset': 4000, 'limit': 18}
        self.assertIsNone(self.workflow.request_action_scope(self.context))
        self.assertFalse(self.workflow.redundant_candidate_read(decision, self.context))
        self.assertIsNone(self.workflow.guard(decision, self.context))
        shown = self.observe('read_file', {'path': path, 'offset': 4000, 'limit': 18},
            {'ok': True, 'path': path, 'sha256': version, 'offset': 4000,
             'content': text[4000:], 'total': len(text)})
        self.assertEqual(shown['content'], 'int interface = 1;\n')
        self.wire(1200)
        self.context.require_visible_edit([{'kind': 'edit', 'path': path,
            'expected_sha256': version, 'old_text': 'int interface = 1;'}])
        # Observing text does not clear a transaction recovery latch by itself.
        self.assertIn(path, self.workflow.pending_recovery)


class DevelopmentControllerVisibilityTests(unittest.TestCase):
    def test_native_controller_keeps_39_discovered_paths_and_log_before_first_source(self):
        fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.file.unlink()
        for path in OBSERVED_PATHS:
            target = fixture.root / 'work/repo' / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('observed source\n', encoding='utf-8')
        lines = ['ordinary build output\n'] * 1125
        for raw in OBSERVED_LOG.splitlines():
            number, text = raw.split(':', 1)
            lines[int(number) - 1] = text.lstrip() + '\n'
        (fixture.root / 'input/initial-build.log').write_text(''.join(lines), encoding='utf-8')
        def first_source(history):
            facts = json.loads(history[0]['content'])
            self.assertIn('input/debian/libbpp-raa4.symbols.amd64', facts['discovered_file_paths'])
            self.assertIn('input/debian/rules', facts['discovered_file_paths'])
            hint = facts['repair_workflow']['first_source_execution']
            self.assertEqual(hint['targets'][0]['path'], 'input/debian/libbpp-raa4.symbols.amd64')
            self.assertIn('input/debian/rules', [target['path'] for target in hint['targets']])
            self.assertFalse(hint['evidence_required'])
            logs = ''.join(window['text'] for window in facts['initial']['log_windows'])
            self.assertIn('1048: dpkg-gensymbols: warning:', logs)
            return {'action': 'read_file', 'path': 'input/debian/libbpp-raa4.symbols.amd64'}
        original = ContextManager.rebuild
        with patch.object(ContextManager, 'rebuild', lambda context, level, budget: original(context, 2, budget)):
            report, provider, _ = fixture.run_script([
                [{'action': 'list_files'}, {'action': 'read_log_window', 'start': 1039, 'count': 60}],
                first_source, {'action': 'finish', 'message': 'Source observed; build unverified'}],
                protocol_profile='deepseek', native_chat=True)
        self.assertEqual(report['http_attempts'], 3)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertIn('input/debian/libbpp-raa4.symbols.amd64', report['evidence_state']['sources'])
        wire = json.loads(provider.bodies[1])
        facts = json.loads(wire['messages'][1]['content'])
        self.assertIn('input/debian/libbpp-raa4.symbols.amd64', facts['discovered_file_paths'])
        self.assertEqual(report['progress'][0]['new_files'], 39)



if __name__ == '__main__':
    unittest.main()
