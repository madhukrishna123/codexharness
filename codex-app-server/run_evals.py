import argparse
import json
from pathlib import Path

from websockets.exceptions import WebSocketException

from chat import AppServerChat, DEFAULT_MODEL, connect_to_app_server
from eval_grader import grade_turn


DATASET = Path(__file__).with_name('eval_cases.json')


def run_case(case, url, model):
    with connect_to_app_server(url) as connection:
        chat = AppServerChat(connection, model, client_name='drop_ship_evals')
        failures = []
        previous_calls = []
        try:
            for turn, expected in enumerate(case['turns'], 1):
                calls = {}

                def observe(event):
                    item = event.get('params', {}).get('item', {})
                    if (event['method'] in ('item/started', 'item/completed')
                            and item.get('type') == 'mcpToolCall'):
                        calls[item['id']] = item

                answer = chat.ask(expected['message'], observe=observe)
                observed = list(calls.values())
                checks = grade_turn(expected, answer, observed, previous_calls)
                failures.extend(f'turn {turn}: {error}' for error in checks)
                if failures:
                    break
                previous_calls = observed
        finally:
            try:
                chat.request('thread/delete', {'threadId': chat.thread_id})
            except (OSError, RuntimeError, WebSocketException):
                failures.append('could not clean up the eval thread')
        return failures


def main():
    parser = argparse.ArgumentParser(description='Evaluate Drop Ship Chat through Codex App Server.')
    parser.add_argument('--url', required=True, help='WebSocket URL of the App Server to evaluate')
    parser.add_argument('--model', default=DEFAULT_MODEL)
    parser.add_argument('--case', help='Run only this case ID')
    args = parser.parse_args()
    dataset = json.loads(DATASET.read_text(encoding='utf-8'))
    cases = [case for case in dataset['fixture'] if not args.case or case['id'] == args.case]
    if not cases:
        parser.error('No cases matched the requested suite and case ID')

    print(f'Fixture suite v{dataset["version"]} with {args.model}', flush=True)
    passed = 0
    for case in cases:
        try:
            failures = run_case(case, args.url, args.model)
        except (OSError, RuntimeError, WebSocketException) as error:
            failures = [f'could not complete the App Server run ({type(error).__name__})']
        if failures:
            print(f'FAIL {case["id"]}: {", ".join(failures)}', flush=True)
        else:
            print(f'PASS {case["id"]}', flush=True)
            passed += 1
    print(f'{passed}/{len(cases)} passed')
    return int(passed != len(cases))


if __name__ == '__main__':
    raise SystemExit(main())
