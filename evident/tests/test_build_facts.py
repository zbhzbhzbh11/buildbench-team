import unittest
from tools.validation.build_facts import collect_build_facts, validate_query, claim_probe


class BuildFactsTests(unittest.TestCase):
    def test_actual_versions_bind_fingerprint(self):
        a=collect_build_facts(dict(candidate_sha256='a',packages=['p 1'],python='3.13',defines=['pythons python313']))
        b=collect_build_facts(dict(candidate_sha256='a',packages=['p 2'],python='3.13',defines=['pythons python313']))
        self.assertNotEqual(a['fingerprint'],b['fingerprint'])

    def test_no_shell_and_no_unbounded_query(self):
        validate_query('files','jellyfish')
        for query in ['x; cat /etc/passwd','$(id)','../../a','x\ny','']:
            with self.assertRaises(ValueError): validate_query('files',query)
        with self.assertRaises(ValueError): validate_query('shell','id')

    def test_two_shared_probes(self):
        state={}
        claim_probe(state,'p');claim_probe(state,'p')
        with self.assertRaises(ValueError):claim_probe(state,'p')
