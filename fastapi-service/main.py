from contextlib import contextmanager
from hashlib import sha256
import hmac
import logging
import os
from pathlib import Path
import secrets
import sqlite3
import sys
from threading import Lock
from time import perf_counter
from typing import Annotated, Literal
from urllib.error import URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import ProxyHandler, build_opener

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware
from websockets.exceptions import WebSocketException

WORKSPACE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKSPACE / 'codex-app-server'))
sys.path.insert(0, str(WORKSPACE))
from chat import AppServerChat, AppServerClient, DEFAULT_MODEL, SERVER_URL, TurnFailed, connect_to_app_server
from drop_ship_observability import STORE, TurnTrace, elapsed_ms


APP_SERVER_URL = os.getenv('DROP_SHIP_APP_SERVER_URL', SERVER_URL)
MODEL = os.getenv('DROP_SHIP_MODEL', DEFAULT_MODEL)
SESSION_KEY = secrets.token_bytes(32)
ACTIVE_THREADS = set()
THREAD_LOCK = Lock()
LOGGER = logging.getLogger(__name__)

app = FastAPI(title='Drop Ship Chat')
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost'])


@app.middleware('http')
async def observe_chat(request: Request, call_next):
    if request.method != 'POST' or request.url.path != '/api/chat':
        return await call_next(request)
    trace = TurnTrace()
    request.state.turn_trace = trace
    try:
        response = await call_next(request)
    except Exception as error:
        LOGGER.error('Unexpected chat request error (%s).', type(error).__name__)
        response = JSONResponse({'detail': 'The request could not be completed.'}, status_code=500)
    response.headers['X-Request-ID'] = trace.request_id
    await run_in_threadpool(STORE.record_turn, trace, response.status_code)
    return response


class ChatRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
    conversation_id: Annotated[str, StringConstraints(max_length=150)] | None = None


class ChatReply(BaseModel):
    conversation_id: str
    answer: str


def conversation_id(thread_id: str) -> str:
    signature = hmac.new(SESSION_KEY, thread_id.encode(), sha256).hexdigest()
    return f'{thread_id}.{signature}'


def observation_conversation_key(thread_id: str) -> str:
    return hmac.new(SESSION_KEY, f'observability:{thread_id}'.encode(), sha256).hexdigest()[:32]


def resolve_thread(token: str | None) -> str | None:
    if token is None:
        return None
    thread_id, _, _ = token.rpartition('.')
    if not thread_id or not token.isascii() or not hmac.compare_digest(token, conversation_id(thread_id)):
        raise HTTPException(410, 'This chat has expired. Start a new chat to continue.')
    return thread_id


@contextmanager
def active_thread(thread_id: str | None):
    if thread_id is None:
        yield
        return
    with THREAD_LOCK:
        if thread_id in ACTIVE_THREADS:
            raise HTTPException(409, 'Wait for the current action to finish.')
        ACTIVE_THREADS.add(thread_id)
    try:
        yield
    finally:
        with THREAD_LOCK:
            ACTIVE_THREADS.remove(thread_id)


@app.get('/api/health')
def health() -> dict[str, bool]:
    address = urlsplit(APP_SERVER_URL)
    scheme = 'https' if address.scheme == 'wss' else 'http'
    ready_url = urlunsplit((scheme, address.netloc, '/readyz', '', ''))
    try:
        with build_opener(ProxyHandler({})).open(ready_url, timeout=2) as response:
            return {'connected': response.status == 200}
    except (OSError, URLError):
        return {'connected': False}


@app.post('/api/chat', response_model=ChatReply)
def send_message(request: Request, chat_request: ChatRequest) -> ChatReply:
    trace = request.state.turn_trace
    thread_id = resolve_thread(chat_request.conversation_id)
    trace.thread_mode = 'resumed' if thread_id else 'new'
    if thread_id:
        trace.conversation_key = observation_conversation_key(thread_id)
    with active_thread(thread_id):
        try:
            connecting = perf_counter()
            with connect_to_app_server(APP_SERVER_URL) as connection:
                trace.connect_ms = elapsed_ms(connecting)
                setting_up = perf_counter()
                try:
                    chat = AppServerChat(connection, MODEL, thread_id=thread_id, client_name='drop_ship_web')
                finally:
                    trace.thread_setup_ms = elapsed_ms(setting_up)
                trace.conversation_key = observation_conversation_key(chat.thread_id)
                asking = perf_counter()
                try:
                    answer = chat.ask(chat_request.message, observe=trace.observe)
                finally:
                    trace.agent_ms = elapsed_ms(asking)
                return ChatReply(conversation_id=conversation_id(chat.thread_id), answer=answer)
        except TimeoutError as error:
            raise HTTPException(504, 'The answer took too long. Please try again.') from error
        except TurnFailed as error:
            LOGGER.warning('Codex turn failed. Request ID: %s', trace.request_id)
            raise HTTPException(502, 'The request could not be completed. Please try again.') from error
        except (OSError, WebSocketException, RuntimeError) as error:
            LOGGER.warning('Codex App Server connection failed. Request ID: %s', trace.request_id)
            raise HTTPException(503, 'The chat service is unavailable. Check that App Server is running.') from error
        finally:
            if trace.connect_ms is None:
                trace.connect_ms = elapsed_ms(connecting)


@app.delete('/api/chat/{token}', status_code=204, response_class=Response)
def delete_chat(token: str) -> Response:
    thread_id = resolve_thread(token)
    with active_thread(thread_id):
        try:
            with connect_to_app_server(APP_SERVER_URL) as connection:
                client = AppServerClient(connection, 'drop_ship_web')
                client.request('thread/delete', {'threadId': thread_id})
        except TimeoutError as error:
            raise HTTPException(504, 'Deleting the chat took too long. Please try again.') from error
        except (OSError, WebSocketException, RuntimeError) as error:
            LOGGER.warning('Codex thread deletion failed: %s', error)
            raise HTTPException(503, 'The chat could not be deleted. Please try again.') from error
    return Response(status_code=204)


@app.get('/observability', include_in_schema=False)
def observability_page():
    return FileResponse(WORKSPACE / 'web-chat' / 'observability.html')


@app.get('/api/observability')
def observability_summary(
    window: Literal['24h', '7d'] = '24h',
    conversation_key: Annotated[str | None, Query(pattern='^[0-9a-f]{32}$')] = None,
):
    try:
        return STORE.summary(86400 if window == '24h' else 7 * 86400, conversation_key)
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(503, 'Observability storage is unavailable.') from error


@app.get('/api/observability/turns/{request_id}')
def observability_turn(request_id: str):
    try:
        turn = STORE.turn(request_id)
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(503, 'Observability storage is unavailable.') from error
    if turn is None:
        raise HTTPException(404, 'Turn not found in the last seven days.')
    return turn


app.mount('/', StaticFiles(directory=WORKSPACE / 'web-chat', html=True), name='web-chat')
