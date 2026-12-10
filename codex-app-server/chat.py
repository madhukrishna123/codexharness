import argparse
from itertools import count
import json
from pathlib import Path
import sys

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect


WORKSPACE = Path(__file__).resolve().parents[1]
SKILL_NAME = 'drop-ship-agent'
SKILL_FILE = WORKSPACE / '.agents' / 'skills' / SKILL_NAME / 'SKILL.md'
SERVER_URL = 'ws://127.0.0.1:4500'
DEFAULT_MODEL = 'gpt-6.2-sol'


class TurnFailed(RuntimeError):
    pass


def connect_to_app_server(url):
    return connect(url, proxy=None, open_timeout=5, close_timeout=2, max_size=16 * 1024 * 1024)


class AppServerClient:
    def __init__(self, connection, client_name):
        self.connection = connection
        self.request_ids = count(1)
        self.request('initialize', {
            'clientInfo': {'name': client_name, 'version': '1.0.0'},
        })
        self.send({'method': 'initialized', 'params': {}})

    def send(self, message):
        self.connection.send(json.dumps(message))

    def receive(self):
        while True:
            message = json.loads(self.connection.recv(timeout=180))
            if 'id' not in message or 'method' not in message:
                return message
            self.send({'id': message['id'], 'error': {
                'code': -32601, 'message': 'This read-only client does not handle interactive tool requests.',
            }})

    def start_request(self, method, params):
        request_id = next(self.request_ids)
        self.send({'id': request_id, 'method': method, 'params': params})
        return request_id

    def request(self, method, params):
        request_id = self.start_request(method, params)
        while True:
            message = self.receive()
            if message.get('id') == request_id:
                if 'error' in message:
                    raise RuntimeError(f'{method}: {message["error"]["message"]}')
                return message['result']


class AppServerChat(AppServerClient):
    def __init__(self, connection, model, *, thread_id=None, client_name='drop_ship_chat'):
        super().__init__(connection, client_name)
        skills = self.request('skills/list', {'cwds': [str(WORKSPACE)]})
        self.skill = next((
            skill for workspace in skills['data'] for skill in workspace['skills']
            if skill['name'] == SKILL_NAME and skill.get('enabled', True)
        ), None)
        if self.skill is None:
            raise RuntimeError(f'App Server could not find the enabled {SKILL_NAME} skill in {WORKSPACE}.')

        # Use the same instructions for native skill discovery and thread policy.
        skill_text = SKILL_FILE.read_text(encoding='utf-8')
        _, _, instructions = skill_text.partition('\n---\n')
        if not instructions.strip():
            raise RuntimeError(f'Missing instructions in {SKILL_FILE}.')
        thread_params = {
            'cwd': str(WORKSPACE), 'model': model, 'sandbox': 'read-only',
            'approvalPolicy': 'never',
            'developerInstructions': instructions.strip(),
        }
        if thread_id is None:
            result = self.request('thread/start', thread_params)
        else:
            result = self.request('thread/resume', {**thread_params, 'threadId': thread_id})
        self.thread_id = result['thread']['id']

    def ask(self, question, *, observe=None):
        if not question.startswith(f'${SKILL_NAME}'):
            question = f'${SKILL_NAME} {question}'
        request_id = self.start_request('turn/start', {
            'threadId': self.thread_id,
            'input': [
                {'type': 'skill', 'name': SKILL_NAME, 'path': self.skill['path']},
                {'type': 'text', 'text': question},
            ],
        })
        final_answer = None
        unclassified_answer = None
        turn_id = None
        while True:
            message = self.receive()
            if message.get('id') == request_id:
                if 'error' in message:
                    raise TurnFailed(message['error']['message'])
                turn_id = message['result']['turn']['id']
                continue

            params = message.get('params', {})
            if params.get('threadId', self.thread_id) != self.thread_id:
                continue
            if message.get('method') == 'turn/started' and turn_id is None:
                turn_id = params['turn']['id']
            event_turn = params.get('turnId') or params.get('turn', {}).get('id')
            if turn_id is not None and event_turn is not None and event_turn != turn_id:
                continue
            if observe is not None and turn_id is not None and event_turn == turn_id:
                observe(message)
            if message.get('method') == 'item/completed':
                item = params['item']
                if item['type'] == 'agentMessage' and item['text']:
                    phase = item.get('phase')
                    if phase == 'final_answer':
                        final_answer = item['text']
                    elif phase is None:
                        unclassified_answer = item['text']
            if message.get('method') == 'turn/completed':
                turn = params['turn']
                if turn['status'] != 'completed':
                    detail = (turn.get('error') or {}).get('message') or turn['status']
                    raise TurnFailed(detail)
                return final_answer or unclassified_answer or 'No final answer was returned.'


def main():
    parser = argparse.ArgumentParser(description='Chat with the drop-ship agent on Codex App Server.')
    parser.add_argument('--url', default=SERVER_URL, help='App Server WebSocket URL')
    parser.add_argument('--model', default=DEFAULT_MODEL, help='Codex model for the thread')
    args = parser.parse_args()

    try:
        with connect_to_app_server(args.url) as connection:
            chat = AppServerChat(connection, args.model)
            print('Drop-ship agent ready. Type /exit to quit.')
            while True:
                question = input('You> ').strip()
                if question == '/exit':
                    return 0
                if question:
                    try:
                        answer = chat.ask(question)
                    except TurnFailed as error:
                        print(f'Codex: {error}', file=sys.stderr)
                    else:
                        print(f'Codex: {answer}', flush=True)
    except (EOFError, KeyboardInterrupt):
        print()
        return 0
    except TimeoutError:
        print(f'App Server at {args.url} did not respond in time.', file=sys.stderr)
    except (OSError, WebSocketException, RuntimeError) as error:
        print(f'App Server at {args.url}: {error}', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
