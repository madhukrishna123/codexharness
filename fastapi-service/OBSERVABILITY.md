# Follow a chat turn through the agent

Open `/observability` to inspect recent turns. The project uses the existing `conversation_id` to resume a thread. Telemetry stores a derived conversation key to group those turns and gives each HTTP request a separate `X-Request-ID` so you can inspect one turn at a time.

## Start the fixture lab

Run each block from the workspace root in a separate PowerShell window. If you already have a fixture lab running on these ports, use its [chat](http://127.0.0.1:8081/) and [dashboard](http://127.0.0.1:8081/observability).

**1. Fixture MCP on port 8000**

```powershell
$env:DROP_SHIP_OBSERVABILITY_DB = Join-Path $PWD '.local/observability-lab.sqlite3'
.\.venv\Scripts\python.exe .\oracle-mcp\server.py --fixture --port 8000
```

**2. Codex App Server on port 4501**

```powershell
$env:NO_PROXY = (@($env:NO_PROXY, '127.0.0.1', 'localhost') | Where-Object { $_ }) -join ','
codex app-server --listen ws://127.0.0.1:4501 -c "mcp_servers.drop_ship_orders.url='http://127.0.0.1:8000/mcp'" -c "model='gpt-6.2-sol'"
```

If `codex` is missing from `PATH`, use the [bundled executable](../codex-app-server/README.md#connect-a-custom-app-server-client).

**3. Lab FastAPI on port 8081**

```powershell
$env:DROP_SHIP_OBSERVABILITY_DB = Join-Path $PWD '.local/observability-lab.sqlite3'
$env:DROP_SHIP_APP_SERVER_URL = 'ws://127.0.0.1:4501'
.\.venv\Scripts\python.exe -m uvicorn main:app --app-dir .\fastapi-service --host 127.0.0.1 --port 8081 --no-access-log
```

## Run the exercises

| In the lab chat | In the dashboard |
| --- | --- |
| Ask `Which sales orders are linked to PO-67890?` | A new thread and a successful lookup. Find `X-Request-ID` on the `POST /api/chat` response in your browser’s Network tab, then paste it into **Find**. |
| Follow up with `What PO number did I just ask about?` | A resumed thread. Select **Show this conversation** to find both turns under the same conversation key. |
| Start a new chat and enter `8675309` | A clarifying question and **No lookup performed**. |
| Ask `Find matching drop-ship orders for the exact sales order reference "MISSING". The quoted text is the literal fixture reference.` | A completed lookup with **No matches**. |
| Ask the same question with `"DB-FAILURE"` as the literal reference. | A tool outcome of **Lookup failed**, even if the chat returned an answer explaining the failure. |

The **Agent loop** shows the steps App Server reported, including model work, tool requests and returns, and the final answer. The **MCP activity** table counts calls by outcome even when the MCP service has sent no telemetry. The **MCP service metrics** table shows direct measurements across all conversations. An empty source means no telemetry was received in the time window. The **Timings** section shows elapsed time at each stage, and the token panel shows the latest sample reported for the turn.
