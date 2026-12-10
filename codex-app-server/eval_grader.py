import re


def tool_result(call):
    return (call.get('result') or {}).get('structuredContent') or {}


def grade_call(call, expected, previous_cursor):
    failures = []
    if call.get('server') != 'drop_ship_orders' or call.get('tool') != expected['tool']:
        return ['selected the wrong MCP tool']
    arguments = call.get('arguments') or {}
    for field, value in expected.get('arguments', {}).items():
        if arguments.get(field) != value:
            failures.append(f'wrong tool argument: {field}')
    if expected.get('reuse_previous_cursor'):
        if not previous_cursor or arguments.get('cursor') != previous_cursor:
            failures.append('did not reuse the previous page cursor')
    elif arguments.get('cursor') is not None:
        failures.append('sent a cursor on the first page')

    result = tool_result(call)
    if not result:
        return [*failures, 'no structured MCP result']
    records = result.get('records', [])
    expected_result = expected.get('result', {})
    for field, actual in (
        ('status', result.get('status')),
        ('record_count', len(records)),
        ('has_next_cursor', bool(result.get('next_cursor'))),
    ):
        if field in expected_result and actual != expected_result[field]:
            failures.append(f'wrong MCP result: {field}')
    for field, values in expected_result.get('record_values', {}).items():
        if [record.get(field) for record in records] != values:
            failures.append(f'unexpected values in MCP field: {field}')
    return failures


def grade_turn(expected, answer, calls, previous_calls):
    failures = []
    expected_calls = expected['calls']
    if len(calls) != len(expected_calls):
        failures.append(f'expected {len(expected_calls)} MCP calls, saw {len(calls)}')
    previous_cursor = tool_result(previous_calls[-1]).get('next_cursor') if previous_calls else None
    for call, expected_call in zip(calls, expected_calls):
        failures.extend(grade_call(call, expected_call, previous_cursor))

    pattern = expected.get('answer_pattern')
    if pattern and not re.search(pattern, answer.strip(), flags=re.IGNORECASE | re.DOTALL):
        failures.append('answer did not match expected behavior')
    if any(value not in answer for value in expected.get('answer_contains', [])):
        failures.append('answer omitted a required value')
    if any(value.casefold() in answer.casefold() for value in expected.get('answer_excludes', [])):
        failures.append('answer included a disallowed label')
    for field in expected.get('answer_fields', []):
        values = {
            str(record[field])
            for call in calls for record in tool_result(call).get('records', [])
            if record.get(field) is not None
        }
        if not values:
            failures.append(f'MCP returned no value to grade for {field}')
        elif any(not re.search(rf'(?<!\w){re.escape(value)}(?!\w)', answer) for value in values):
            failures.append(f'answer omitted an exact MCP value from {field}')
    return failures
