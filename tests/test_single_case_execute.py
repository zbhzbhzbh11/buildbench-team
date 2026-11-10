import unittest

from tools.single_case_execute import validate_launch


class LaunchTests(unittest.TestCase):
    def example(self):
        config = dict(experiment_id='one-uhub', agent_total_seconds=1200,
                      max_rounds=1, website_write_enabled=False,
                      cases=[dict(case_id='lp-noble-uhub-6d84782cad')])
        policy = dict(schema='buildbench-single-case-group-authorization-v1',
                      scope='single_case_R1_same_authority', experiment_id='one-uhub',
                      case_id='lp-noble-uhub-6d84782cad', fixed_denominator=1,
                      max_workers=1, agent_total_seconds=1200,
                      allow_new_group_repeat_R1=False)
        return dict(schema='buildbench-single-case-launch-v1'), policy, config

    def test_only_explicit_single_case(self):
        launch, policy, config = self.example()
        validate_launch(launch, policy, config)
        for field, value in [('fixed_denominator', 200), ('max_workers', 4),
                             ('allow_new_group_repeat_R1', True),
                             ('case_id', 'another-case')]:
            changed = {**policy, field: value}
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_launch(launch, changed, config)

    def test_no_second_round_or_website(self):
        launch, policy, config = self.example()
        for field, value in [('max_rounds', 2), ('website_write_enabled', True),
                             ('agent_total_seconds', 1201)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_launch(launch, policy, {**config, field: value})


if __name__ == '__main__':
    unittest.main()
