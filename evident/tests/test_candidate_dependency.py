import unittest
from tools.validation.docker_build import _container_script
from tools.validation.failure_evidence import classify_dependency_failure


class CandidateDependencyTests(unittest.TestCase):
    def test_same_defines_for_query_and_build(self):
        s = _container_script('x.spec', None, 'linux/riscv64', False, True, True, False, ['pythons python313'], '/usr/bin/python3.13')
        query = s[s.index('rpmspec -q'):s.index('> /tmp/buildrequires.txt')]
        self.assertIn("--define 'pythons python313'", query)
        self.assertIn('__python3 /usr/bin/python3.13', query)

    def test_provider_query_accepts_documented_no_match_exit(self):
        s=_container_script('x.spec',None,'linux/riscv64',False,True,True,False,[])
        self.assertIn('provider_rc=104',s)

    def test_missing_candidate_dependency_is_recoverable(self):
        log = 'EVIDENT_DEPENDENCY=' + '{"requirement":"newcap >= 1","repository_healthy":true,"provider_missing":true,"original_requirements":["oldcap"]}'
        r = classify_dependency_failure(log)
        self.assertTrue(r['recoverable'])
        self.assertEqual(r['status'], 'failed')

    def test_original_missing_or_repository_failure_not_recoverable(self):
        for healthy, original in [(False, []), (True, ['newcap >= 1'])]:
            import json
            r = classify_dependency_failure('EVIDENT_DEPENDENCY=' + json.dumps(dict(requirement='newcap >= 1',repository_healthy=healthy,provider_missing=True,original_requirements=original)))
            self.assertFalse(r['recoverable'])
        self.assertFalse(classify_dependency_failure('not found exit88')['recoverable'])
