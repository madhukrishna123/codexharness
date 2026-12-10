# Drop Ship Chat

This demo runs Codex App Server, a read-only MCP with synthetic data, and a FastAPI chat UI. Example references are `SO-12345`, `PO-67890`, and `ASN-900`.

## Start on Linux

Install Python 3.12 and [Codex CLI](https://learn.chatgpt.com/docs/codex/cli#install-codex). Set up [App Server authentication](codex-app-server/README.md#authenticate-on-the-oci-host) under the account running the service.

Run the following commands from the repository root to install dependencies and start MCP.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r oracle-mcp/requirements.txt -r fastapi-service/requirements.txt
.venv/bin/python oracle-mcp/server.py
```

In a second terminal from the same directory, start Codex App Server.

```bash
codex app-server --listen ws://127.0.0.1:4500
```

In a third terminal, start the web app.

```bash
.venv/bin/python -m uvicorn main:app --app-dir fastapi-service --host 127.0.0.1 --port 8080
```

Open [Drop Ship Chat](http://127.0.0.1:8080) locally. On an OCI VM, forward port 8080 using your existing SSH connection settings and open the same address on your computer.

```bash
ssh -N -L 8080:127.0.0.1:8080 opc@YOUR_VM_HOST
```

## Verify

```bash
.venv/bin/python oracle-mcp/test/check_mcp.py --fixtures
.venv/bin/python codex-app-server/run_evals.py --url ws://127.0.0.1:4500
```

See the [MCP tools](oracle-mcp/README.md), [App Server and evals](codex-app-server/README.md), and [chat API](fastapi-service/README.md).
