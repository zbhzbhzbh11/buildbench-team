"""Validate model-owned nested JSON before any evidence state mutation."""
import json


class RecordArgumentsError(ValueError):
    def __init__(self, field, expected):
        self.field, self.expected = field, expected
        super().__init__(field + ': expected ' + expected)


def parse_record(raw, tool):
    def require(value, kind, field):
        if type(value) is not kind:
            raise RecordArgumentsError(field, kind.__name__)

    def walk(value, field):
        require(value, dict, field)
        for key, item in value.items():
            path = field + '.' + key
            if key in ('evidence_refs',):
                require(item, list, path)
                for i, ref in enumerate(item):
                    require(ref, str, path + '[' + str(i) + ']')
            elif key in ('prerequisites', 'expected_observation', 'hypotheses'):
                require(item, list, path)
                for i, member in enumerate(item):
                    walk(member, path + '[' + str(i) + ']')
                    if key == 'expected_observation' and not isinstance(member.get('observation_id'), str):
                        raise RecordArgumentsError(path + '[' + str(i) + '].observation_id', 'str')
            elif key in ('relation', 'feedback_analysis'):
                walk(item, path)
            elif key in ('observations', 'transition_checks'):
                require(item, dict, path)
                for name, member in item.items():
                    walk(member, path + '.' + name)
            elif key == 'hypothesis':
                if type(item) is dict:
                    walk(item, path)
                    if not isinstance(item.get('hypothesis_id'), str):
                        raise RecordArgumentsError(path + '.hypothesis_id', 'existing hypothesis_id string (or use hypothesis as description string)')
                else:
                    require(item, str, path)
            elif key in ('revision', 'expected_revision'):
                require(item, int, path)
            elif key in ('stage_executed', 'claimed_exists', 'confirmed', 'change_effective', 'trial_prerequisites_checked', 'falsification_condition_met'):
                require(item, bool, path)
            elif key in ('repair_id', 'issue_id', 'hypothesis_id', 'event_id', 'state', 'reason', 'source'):
                require(item, str, path)
    try:
        record = json.loads(raw)
    except (ValueError, TypeError):
        raise RecordArgumentsError('$', 'JSON object') from None
    walk(record, '$')
    if tool == 'record_repair' and 'hypothesis_id' in record:
        raise RecordArgumentsError('$.hypothesis_id', 'hypothesis: {hypothesis_id: existing ID, revision: integer}, or hypothesis: description string')
    return record
