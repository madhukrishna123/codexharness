# Drop-ship Codex App Server

The [fixture MCP server](../oracle-mcp/README.md) runs separately and serves synthetic order data. Codex App Server runs agent threads and connects to MCP over loopback HTTP. Its clients send questions and receive streamed answers over JSON-RPC. [Codex App Server protocol](https://learn.chatgpt.com/docs/app-server)

## Authenticate on the OCI host

Sign in with the OpenAI project API key under the Linux account that will run Codex App Server. Use the same `CODEX_HOME` for login and for the service if you configure a separate state directory. [Codex API key login](https://learn.chatgpt.com/docs/auth#sign-in-with-an-api-key)

```bash
read -rs -p 'OpenAI project API key: ' drop_ship_openai_key
printf '\n'
printf '%s\n' "$drop_ship_openai_key" | codex login --with-api-key
unset drop_ship_openai_key
codex login status
```

The App Server uses this credential for OpenAI inference. FastAPI selects the model when it creates or resumes a thread. Set `DROP_SHIP_MODEL` in the FastAPI service environment to a model available to the OpenAI project. The command-line chat and eval runner accept the same model via `--model`. Use the App Server's `model/list` method to check model availability, then run the fixture evals to verify a complete turn. [App Server model listing](https://learn.chatgpt.com/docs/app-server)

## Start fixture MCP

From the workspace root, start MCP in one PowerShell session:

```powershell
.\.venv\Scripts\python.exe .\oracle-mcp\server.py --fixture
```

To use the fixture with Python chat, start a separate App Server on port `4501` and point it at fixture MCP:

```powershell
codex app-server --listen ws://127.0.0.1:4501 -c "mcp_servers.drop_ship_orders.url='http://127.0.0.1:8000/mcp'"
```

Launch `chat.py --url ws://127.0.0.1:4501` for that fixture session.

## Run agent evals

Point the fixture suite at a dedicated App Server connected to fixture MCP. The eval runner creates a fresh thread for each case, keeps the thread for follow-up turns, and deletes the test thread afterward. It prints case IDs and failed checks and exits with code 1 when any case fails.

```powershell
.\.venv\Scripts\python.exe .\codex-app-server\run_evals.py --url ws://127.0.0.1:4501
```

Add prompts and expected behavior in [eval_cases.json](eval_cases.json). [eval_grader.py](eval_grader.py) grades the tool calls and user-facing answer. Run `--case continue_po_schedule_page` to inspect just the pagination case.


## Use Codex in VS Code

Open this workspace in VS Code and open the Codex sidebar. Codex loads the project MCP registration from a trusted workspace. [Codex configuration](https://learn.chatgpt.com/docs/config-file/config-basic)

## Open the Python chat client

With App Server listening on `ws://127.0.0.1:4500` and MCP running, run these commands from the workspace root:

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\codex-app-server\requirements.txt
.\.venv\Scripts\python.exe .\codex-app-server\chat.py
```

At the `You>` prompt, enter a purchase order, sales order, or ASN from the synthetic dataset. The client creates one thread per chat and attaches `drop-ship-agent` to each turn. App Server runs the skill and calls MCP. Type `/exit` to close the client.

## Connect the native terminal client to App Server

From the workspace root, start App Server in a separate PowerShell window while MCP is running:

```powershell
codex app-server --listen ws://127.0.0.1:4500 -c "model='gpt-6.2-sol'"
```

In another PowerShell window, connect the native terminal client from the same workspace:

```powershell
codex --remote ws://127.0.0.1:4500 --sandbox read-only --model gpt-6.2-sol
```

Send a question about a synthetic order, then continue with follow-up questions in the same thread. For the separate fixture instance on port `4501`, you can use `SO-12345`. The local WebSocket transport is experimental. [Connect the Codex terminal client](https://learn.chatgpt.com/docs/app-server#connect-the-cli-terminal-ui)

## Connect a custom App Server client

Have your client launch the built-in server from the workspace root and send an `initialize` request over stdin. Running the command directly in PowerShell leaves it waiting for that request.

```powershell
codex app-server --stdio
```
If PowerShell cannot find `codex`, you can launch the executable bundled with the VS Code extension directly:

```powershell
$codexExe = Get-ChildItem -Path "$env:USERPROFILE\.vscode\extensions\openai.chatgpt-*\bin\windows-x86_64\codex.exe" -File |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1 -ExpandProperty FullName
& $codexExe app-server --stdio
```

The project's Codex configuration points to `http://127.0.0.1:8000/mcp` and enables the three focused tools and the legacy lookup. Run `codex mcp get drop_ship_orders` from the workspace root to inspect the registration. [Project configuration](../.codex/config.toml) · [MCP tool views](../oracle-mcp/README.md)

## Run a drop-ship agent thread

App Server runs the Codex agent. The client sends the user's question and displays the streamed answer. The agent can call the MCP tool using the separate [`drop-ship-agent` skill](../.agents/skills/drop-ship-agent/SKILL.md).

Send newline-delimited JSON, waiting for each request response before continuing. Use the absolute skill path returned by `skills/list` and the thread ID returned by `thread/start`. Choose a supported `model` from `model/list` if the account's default is unavailable. [Codex App Server protocol](https://learn.chatgpt.com/docs/app-server)

```jsonl
{"id":1,"method":"initialize","params":{"clientInfo":{"name":"drop_ship_client","version":"1.0.0"}}}
{"method":"initialized","params":{}}
{"id":2,"method":"skills/list","params":{"cwds":["C:/code/drop-ship-harness"]}}
{"id":3,"method":"thread/start","params":{"cwd":"C:/code/drop-ship-harness","sandbox":"read-only","model":"gpt-6.2-sol"}}
{"id":4,"method":"turn/start","params":{"threadId":"<returned thread ID>","input":[{"type":"skill","name":"drop-ship-agent","path":"<discovered absolute skill path>"},{"type":"text","text":"$drop-ship-agent Which sales order is linked to purchase order PO-67890?"}]}}
```

Read notifications through `turn/completed`. A completed `mcpToolCall` item shows the tool the agent selected. Reuse the same thread ID for follow-up questions.
