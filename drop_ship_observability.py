"""Local, metadata-only observations shared by FastAPI and the drop-ship MCP service."""

from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from math import ceil
import logging
import os
from pathlib import Path
import sqlite3
from threading import Lock
from time import perf_counter, time
from uuid import uuid4


KEEP_SECONDS = 7 * 24 * 60 * 60
LOOKUP_OUTCOMES = {'ok', 'no_matches', 'invalid_input', 'too_many_matches', 'database_error'}
TOOL_ERRORS = {'database_error', 'tool_error'}
REFERENCE_TYPES = {'sales_order', 'purchase_order', 'asn'}
ENTITY_TOOLS = {'get_sales_order': 'sales_order', 'get_purchase_order': 'purchase_order', 'get_asn': 'asn'}
HTTP_OUTCOMES = {
    200: 'completed', 409: 'thread_busy', 410: 'conversation_expired', 422: 'invalid_request',
    500: 'internal_error', 502: 'agent_failed', 503: 'app_server_unavailable', 504: 'timeout',
}
SCHEMA = '''
CREATE TABLE IF NOT EXISTS turns (
    request_id TEXT PRIMARY KEY, started_at REAL NOT NULL, elapsed_ms INTEGER NOT NULL,
    http_status INTEGER NOT NULL, outcome TEXT NOT NULL, conversation_key TEXT,
    thread_mode TEXT, connect_ms INTEGER, thread_setup_ms INTEGER, agent_ms INTEGER,
    input_tokens INTEGER, cached_input_tokens INTEGER, output_tokens INTEGER
);
CREATE INDEX IF NOT EXISTS turns_by_time ON turns(started_at);
CREATE INDEX IF NOT EXISTS turns_by_conversation ON turns(conversation_key, started_at);
CREATE TABLE IF NOT EXISTS tool_calls (
    request_id TEXT NOT NULL REFERENCES turns(request_id) ON DELETE CASCADE,
    sequence INTEGER NOT NULL, tool TEXT NOT NULL, outcome TEXT NOT NULL,
    duration_ms INTEGER, offset_ms INTEGER NOT NULL, reference_type TEXT, matched_orders INTEGER,
    PRIMARY KEY (request_id, sequence)
);
CREATE TABLE IF NOT EXISTS agent_events (
    request_id TEXT NOT NULL REFERENCES turns(request_id) ON DELETE CASCADE,
    sequence INTEGER NOT NULL, event TEXT NOT NULL, offset_ms INTEGER NOT NULL, detail TEXT,
    PRIMARY KEY (request_id, sequence)
);
CREATE TABLE IF NOT EXISTS lookups (
    observed_at REAL NOT NULL, source TEXT NOT NULL, reference_type TEXT NOT NULL,
    outcome TEXT NOT NULL, duration_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS lookups_by_time ON lookups(observed_at);
'''
LOGGER = logging.getLogger(__name__)


def elapsed_ms(started: float) -> int:
    return round((perf_counter() - started) * 1000)


def nonnegative_int(value):
    return value if type(value) is int and value >= 0 else None


@dataclass
class TurnTrace:
    request_id: str = field(default_factory=lambda: uuid4().hex)
    started_at: float = field(default_factory=time)
    started: float = field(default_factory=perf_counter)
    conversation_key: str | None = None
    thread_mode: str | None = None
    connect_ms: int | None = None
    thread_setup_ms: int | None = None
    agent_ms: int | None = None
    tokens: tuple = (None, None, None)
    tool_calls: list = field(default_factory=list)
    agent_events: list = field(default_factory=list)
    _observed_tools: set = field(default_factory=set)

    def observe(self, event):
        method = event.get('method')
        params = event.get('params', {})
        if method == 'turn/started':
            self._record_event('turn_started')
        elif method == 'turn/completed':
            status = params.get('turn', {}).get('status')
            self._record_event('turn_completed', status if status in ('completed', 'failed', 'interrupted') else None)
        elif method == 'error' and params.get('willRetry') is True:
            self._record_event('retrying')
        elif method == 'model/rerouted':
            self._record_event('model_rerouted')
        elif method == 'thread/tokenUsage/updated':
            sample = params.get('tokenUsage', {}).get('last', {})
            self.tokens = tuple(nonnegative_int(sample.get(key)) for key in (
                'inputTokens', 'cachedInputTokens', 'outputTokens',
            ))
        elif method == 'item/started':
            item = params.get('item', {})
            if item.get('type') == 'reasoning':
                self._record_event('model_work_started')
            elif item.get('type') == 'mcpToolCall':
                self._record_event('tool_requested', self._tool_label(item))
        elif method == 'item/completed':
            item = params.get('item', {})
            if item.get('type') == 'mcpToolCall' and item.get('id') not in self._observed_tools:
                self._observed_tools.add(item.get('id'))
                self._record_tool(item)
            elif item.get('type') == 'agentMessage' and item.get('phase') == 'final_answer':
                self._record_event('answer_ready')

    def _record_event(self, event, detail=None):
        self.agent_events.append((event, elapsed_ms(self.started), detail))

    def _tool_label(self, item):
        tool = item.get('tool')
        if item.get('server') == 'drop_ship_orders' and (tool == 'find_drop_ship_orders' or tool in ENTITY_TOOLS):
            return tool
        return 'other_mcp_tool'

    def _record_tool(self, item):
        tool = self._tool_label(item)
        result = item.get('result') or {}
        reference_type = ENTITY_TOOLS.get(tool)
        matched_orders = None
        if tool == 'find_drop_ship_orders':
            arguments = item.get('arguments')
            candidate = arguments.get('reference_type') if isinstance(arguments, dict) else None
            if isinstance(candidate, str) and candidate in REFERENCE_TYPES:
                reference_type = candidate
        outcome = 'unknown'
        if item.get('error') or result.get('isError') or item.get('status') == 'failed':
            outcome = 'tool_error'
        elif tool == 'find_drop_ship_orders' or tool in ENTITY_TOOLS:
            content = result.get('structuredContent') or {}
            status = content.get('status') if isinstance(content, dict) else None
            if isinstance(status, str) and status in LOOKUP_OUTCOMES:
                outcome = status
                orders = content.get('orders')
                returns_sales_orders = content.get('view') == 'sales_orders' or (
                    tool == 'get_sales_order' and content.get('view') == 'header'
                )
                if returns_sales_orders:
                    orders = content.get('records')
                if outcome in ('ok', 'no_matches') and isinstance(orders, list):
                    matched_orders = len(orders)
        elif item.get('status') == 'completed':
            outcome = 'completed'
        self.tool_calls.append((
            tool, outcome, nonnegative_int(item.get('durationMs')), elapsed_ms(self.started),
            reference_type, matched_orders,
        ))
        self._record_event('tool_completed', outcome)


def latency(values):
    values = sorted(values)
    return {f'p{percent}': values[ceil(len(values) * percent / 100) - 1] if values else None
            for percent in (50, 95)}


class TelemetryStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = Lock()
        self._ready = False
        self._next_prune = 0.0
        self._warned = False

    @contextmanager
    def _connect(self):
        with self._lock:
            if not self._ready:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
                    db.execute('PRAGMA journal_mode = WAL')
                    db.executescript(SCHEMA)
                    db.execute('BEGIN IMMEDIATE')
                    columns = {column[1] for column in db.execute('PRAGMA table_info(tool_calls)')}
                    if 'reference_type' not in columns:
                        db.execute('ALTER TABLE tool_calls ADD COLUMN reference_type TEXT')
                    if 'matched_orders' not in columns:
                        db.execute('ALTER TABLE tool_calls ADD COLUMN matched_orders INTEGER')
                self._ready = True
        with closing(sqlite3.connect(self.path, timeout=.2)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys = ON')
            yield db

    def _prune(self, db):
        now = time()
        if now >= self._next_prune:
            cutoff = now - KEEP_SECONDS
            db.execute('DELETE FROM turns WHERE started_at < ?', (cutoff,))
            db.execute('DELETE FROM lookups WHERE observed_at < ?', (cutoff,))
            return now + 3600
        return self._next_prune

    def _write(self, write):
        try:
            with self._connect() as db:
                next_prune = self._prune(db)
                write(db)
            self._next_prune = next_prune
        except (OSError, sqlite3.Error):
            if not self._warned:
                LOGGER.warning('Local observability storage is unavailable.')
                self._warned = True

    def record_turn(self, trace: TurnTrace, status: int):
        duration = elapsed_ms(trace.started)

        def write(db):
            db.execute('''INSERT INTO turns VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''', (
                trace.request_id, trace.started_at, duration, status,
                HTTP_OUTCOMES.get(status, 'internal_error' if status >= 500 else 'request_rejected'),
                trace.conversation_key, trace.thread_mode,
                trace.connect_ms, trace.thread_setup_ms, trace.agent_ms, *trace.tokens,
            ))
            db.executemany('''INSERT INTO tool_calls
                (request_id, sequence, tool, outcome, duration_ms, offset_ms, reference_type, matched_orders)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)''', (
                (trace.request_id, sequence, *call) for sequence, call in enumerate(trace.tool_calls, 1)
            ))
            db.executemany('INSERT INTO agent_events VALUES (?, ?, ?, ?, ?)', (
                (trace.request_id, sequence, *event) for sequence, event in enumerate(trace.agent_events, 1)
            ))
        self._write(write)

    def record_lookup(self, source: str, reference_type: str, outcome: str, duration: int):
        self._write(lambda db: db.execute('INSERT INTO lookups VALUES (?, ?, ?, ?, ?)', (
            time(), source, reference_type if reference_type in REFERENCE_TYPES else 'other', outcome, duration,
        )))

    def summary(self, seconds: int, conversation_key: str | None = None):
        cutoff = time() - seconds
        predicate = 'WHERE t.started_at >= ?'
        parameters = [cutoff]
        if conversation_key is not None:
            predicate += ' AND t.conversation_key = ?'
            parameters.append(conversation_key)
        with self._connect() as db:
            turns = [dict(row) for row in db.execute(f'''
                SELECT t.request_id, t.started_at, t.elapsed_ms, t.http_status, t.outcome,
                       t.conversation_key, t.thread_mode,
                       COUNT(c.sequence) AS tool_count,
                       COALESCE(SUM(c.outcome = 'ok'), 0) AS matched_calls,
                       COALESCE(SUM(c.outcome = 'no_matches'), 0) AS no_matches,
                       COALESCE(SUM(c.outcome IN ('database_error', 'tool_error')), 0) AS tool_errors
                FROM turns t LEFT JOIN tool_calls c USING (request_id)
                {predicate} GROUP BY t.request_id ORDER BY t.started_at DESC
            ''', parameters)]
            lookup_rows = db.execute('''SELECT source, duration_ms, outcome FROM lookups
                                        WHERE observed_at >= ?''', (cutoff,)).fetchall()
        errors = sum(turn['http_status'] >= 500 or turn['tool_errors'] > 0 for turn in turns)
        sources = []
        for source in ('fixture',):
            rows = [row for row in lookup_rows if row['source'] == source]
            sources.append({
                'source': source, 'count': len(rows),
                'errors': sum(row['outcome'] in TOOL_ERRORS for row in rows),
                'no_matches': sum(row['outcome'] == 'no_matches' for row in rows),
                'latency_ms': latency(row['duration_ms'] for row in rows),
            })
        return {
            'count': len(turns), 'errors': errors, 'latency_ms': latency(turn['elapsed_ms'] for turn in turns),
            'recent_turns': turns[:50], 'lookups': sources,
            'mcp_activity': {
                'calls': sum(turn['tool_count'] for turn in turns),
                'matched': sum(turn['matched_calls'] for turn in turns),
                'no_matches': sum(turn['no_matches'] for turn in turns),
                'errors': sum(turn['tool_errors'] for turn in turns),
                'completed_without_calls': sum(turn['tool_count'] == 0 and turn['outcome'] == 'completed'
                                               for turn in turns),
            },
        }

    def turn(self, request_id: str):
        with self._connect() as db:
            row = db.execute('SELECT * FROM turns WHERE request_id = ? AND started_at >= ?',
                             (request_id, time() - KEEP_SECONDS)).fetchone()
            if row is None:
                return None
            calls = db.execute('''SELECT sequence, tool, duration_ms, offset_ms, outcome, reference_type, matched_orders
                                  FROM tool_calls WHERE request_id = ? ORDER BY sequence''', (request_id,))
            events = db.execute('''SELECT event, offset_ms, detail FROM agent_events
                                   WHERE request_id = ? ORDER BY sequence''', (request_id,))
            return {**dict(row), 'tool_calls': [dict(call) for call in calls],
                    'agent_events': [dict(event) for event in events]}


STORE = TelemetryStore(Path(os.getenv(
    'DROP_SHIP_OBSERVABILITY_DB', str(Path(__file__).resolve().parent / '.local' / 'observability.sqlite3'),
)))
