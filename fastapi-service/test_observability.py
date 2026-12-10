from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import time
import unittest
from unittest.mock import patch

from drop_ship_observability import KEEP_SECONDS, TelemetryStore, TurnTrace


class ObservabilityTests(unittest.TestCase):
    def test_turn_persists_allowlisted_metadata_and_deduplicates_calls(self):
        with TemporaryDirectory() as directory:
            store = TelemetryStore(Path(directory) / 'observability.sqlite3')
            trace = TurnTrace()
            call = {'method': 'item/completed', 'params': {'item': {
                'id': 'private-item-id', 'type': 'mcpToolCall', 'server': 'drop_ship_orders',
                'tool': 'find_drop_ship_orders', 'status': 'completed', 'durationMs': 14,
                'arguments': {'reference_type': 'purchase_order', 'reference_number': 'PRIVATE-REFERENCE'},
                'result': {'structuredContent': {'status': 'no_matches', 'orders': ['PRIVATE-RESULT']}},
            }}}
            trace.observe({'method': 'turn/started', 'params': {}})
            trace.observe({**call, 'method': 'item/started'})
            trace.observe({'method': 'item/started', 'params': {'item': {
                'type': 'reasoning', 'content': 'PRIVATE-MODEL-CONTENT',
            }}})
            trace.observe(call)
            trace.observe(call)
            trace.observe({'method': 'thread/tokenUsage/updated', 'params': {'tokenUsage': {
                'last': {'inputTokens': 20, 'cachedInputTokens': 3, 'outputTokens': 4},
            }}})
            store.record_turn(trace, 200)

            detail = store.turn(trace.request_id)
            self.assertEqual(len(detail['tool_calls']), 1)
            self.assertEqual(detail['tool_calls'][0]['outcome'], 'no_matches')
            self.assertEqual(detail['tool_calls'][0]['reference_type'], 'purchase_order')
            self.assertEqual([event['event'] for event in detail['agent_events']], [
                'turn_started', 'tool_requested', 'model_work_started', 'tool_completed',
            ])
            self.assertEqual(detail['output_tokens'], 4)
            summary = store.summary(86400)
            self.assertEqual(summary['errors'], 0)
            self.assertEqual(summary['mcp_activity']['calls'], 1)
            self.assertEqual(summary['mcp_activity']['no_matches'], 1)
            with closing(sqlite3.connect(store.path)) as db:
                contents = '\n'.join(db.iterdump())
            for private in ('private-item-id', 'PRIVATE-REFERENCE', 'PRIVATE-RESULT', 'PRIVATE-MODEL-CONTENT'):
                self.assertNotIn(private, contents)

    def test_expired_turn_tool_calls_and_lookups_are_pruned(self):
        with TemporaryDirectory() as directory:
            store = TelemetryStore(Path(directory) / 'observability.sqlite3')
            old = time() - KEEP_SECONDS - 10
            trace = TurnTrace(started_at=old)
            trace.tool_calls.append(('find_drop_ship_orders', 'ok', 10, 20, 'purchase_order', 1))
            trace.observe({'method': 'turn/started', 'params': {}})
            with patch('drop_ship_observability.time', return_value=old):
                store.record_turn(trace, 200)
                store.record_lookup('fixture', 'purchase_order', 'ok', 10)
            store.record_turn(TurnTrace(), 200)
            with closing(sqlite3.connect(store.path)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM turns').fetchone()[0], 1)
                self.assertEqual(db.execute('SELECT count(*) FROM tool_calls').fetchone()[0], 0)
                self.assertEqual(db.execute('SELECT count(*) FROM agent_events').fetchone()[0], 0)
                self.assertEqual(db.execute('SELECT count(*) FROM lookups').fetchone()[0], 0)

    def test_unavailable_storage_does_not_raise_in_request_path(self):
        with TemporaryDirectory() as directory:
            parent_file = Path(directory) / 'file'
            parent_file.touch()
            store = TelemetryStore(parent_file / 'observability.sqlite3')
            with self.assertLogs('drop_ship_observability', level='WARNING') as logs:
                store.record_turn(TurnTrace(), 200)
                store.record_lookup('fixture', 'sales_order', 'ok', 10)
            self.assertEqual(len(logs.output), 1)

    def test_existing_tool_table_gains_metadata_columns(self):
        with TemporaryDirectory() as directory:
            store = TelemetryStore(Path(directory) / 'legacy.sqlite3')
            with closing(sqlite3.connect(store.path)) as db, db:
                db.execute('''CREATE TABLE tool_calls (
                    request_id TEXT, sequence INTEGER, tool TEXT, outcome TEXT,
                    duration_ms INTEGER, offset_ms INTEGER
                )''')
                db.execute("INSERT INTO tool_calls VALUES ('earlier', 1, 'find_drop_ship_orders', 'ok', 14, 20)")
            store.summary(86400)
            with closing(sqlite3.connect(store.path)) as db:
                self.assertEqual(db.execute('SELECT reference_type, matched_orders FROM tool_calls').fetchone(), (None, None))
