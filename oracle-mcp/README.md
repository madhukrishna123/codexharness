# Fixture MCP

The MCP service serves the synthetic rows in [test/fixtures.py](test/fixtures.py) over Streamable HTTP at `http://127.0.0.1:8000/mcp`.

| Tool | Supported views |
|---|---|
| `get_sales_order` | `header`, `lines`, `line_details`, `purchase_orders`, `asns` |
| `get_purchase_order` | `header`, `schedules`, `schedule_details`, `ship_dates`, `draft_schedules`, `requisitions`, `sales_orders`, `asns` |
| `get_asn` | `header`, `lines`, `purchase_orders`, `sales_orders` |

Each focused tool takes an exact `reference_number` and a `view`. It returns up to `limit` records (default 50, range 1?100). Pass `next_cursor` as `cursor` with the same tool, reference, and view to continue. A null cursor marks the last page. The legacy `find_drop_ship_orders` tool returns the full synthetic order graph.

Start and test the service from the repository root.

```bash
.venv/bin/python oracle-mcp/server.py
# In another terminal:
.venv/bin/python oracle-mcp/test/check_mcp.py --fixtures
```

Use `--port` to select a different port. The `DB-FAILURE` reference simulates a lookup error for testing.
