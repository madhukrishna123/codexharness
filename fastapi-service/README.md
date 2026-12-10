# Drop Ship Chat API

The FastAPI backend is in this folder. The browser interface is in [web-chat](../web-chat). FastAPI serves that folder at `/` so the browser and API share an origin. Codex App Server runs agent threads and uses the existing drop-ship MCP registration.

## Start

With App Server listening on `ws://127.0.0.1:4500` and MCP running, execute these commands from the workspace root:

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\fastapi-service\requirements.txt
.\.venv\Scripts\python.exe -m uvicorn main:app --app-dir .\fastapi-service --host 127.0.0.1 --port 8080 --no-access-log
```

Open `http://127.0.0.1:8080` for the web chat or `http://127.0.0.1:8080/docs` for Swagger. Run a single local API process. The browser keeps recent chats for the lifetime of the tab, and an API restart invalidates existing conversation IDs.

Use the **×** next to a recent chat and confirm to delete its saved Codex conversation. For conversations with an expired ID, the browser can remove its copy of the chat.

`DROP_SHIP_APP_SERVER_URL` and `DROP_SHIP_MODEL` can override the local WebSocket address and Codex model. Refer to the [App Server setup](../codex-app-server/README.md) for the fixture endpoint.

Open `/observability` to inspect recent chat turns, MCP calls, and lookup timings. The [fixture lab walkthrough](OBSERVABILITY.md) shows how to trace a request and group follow-up turns by conversation.

## API

- `GET /api/health` checks whether App Server is reachable.
- `POST /api/chat` accepts a JSON `message`. It returns `answer` and a `conversation_id`. Include that ID with the next message to resume the same Codex thread.
- `POST /api/chat` responses include `X-Request-ID`. Use this ID with `GET /api/observability/turns/{request_id}` to inspect the turn. `GET /api/observability?window=24h` provides aggregate and recent-turn data, with an optional `conversation_key` filter.
- `DELETE /api/chat/{conversation_id}` permanently deletes that Codex conversation and returns HTTP `204`.

```powershell
$url = 'http://127.0.0.1:8080/api/chat'
$first = Invoke-RestMethod -Uri $url -Method Post -ContentType 'application/json' -Body (@{
    message = 'Which sales order is linked to purchase order PO-67890?'
} | ConvertTo-Json)
Invoke-RestMethod -Uri $url -Method Post -ContentType 'application/json' -Body (@{
    message = 'Which fulfillment lines have an ASN?'
    conversation_id = $first.conversation_id
} | ConvertTo-Json)
```
