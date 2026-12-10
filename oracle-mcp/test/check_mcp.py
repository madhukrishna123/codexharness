import argparse
import asyncio
import json

from mcp import Client


TOOL_NAME = 'find_drop_ship_orders'
ENTITY_TOOLS = {'sales_order': 'get_sales_order', 'purchase_order': 'get_purchase_order', 'asn': 'get_asn'}


async def call_lookup(client, tool_name, arguments):
    result = await client.call_tool(tool_name, arguments)
    if result.is_error or not isinstance(result.structured_content, dict):
        raise RuntimeError(result.model_dump_json())
    return result.structured_content


async def lookup(client, reference_type, reference_number):
    return await call_lookup(client, TOOL_NAME, {
        'reference_type': reference_type, 'reference_number': reference_number,
    })


async def check_entity_fixtures(client):
    scenarios = {
        'sales_order': ('SO-12345', {
            'header': ('sales_order_status', ['OPEN']), 'lines': ('fulfillment_line_id', ['101', '102']),
            'line_details': ('ship_set_name', ['SHIP-SET-1', 'SHIP-SET-1']),
            'purchase_orders': ('purchase_order_number', ['PO-67890']), 'asns': ('asn_number', ['ASN-900']),
        }),
        'purchase_order': ('PO-67890', {
            'header': ('purchase_order_status', ['OPEN']), 'schedules': ('schedule_id', ['201', '202']),
            'schedule_details': ('shipping_qty', ['2.5', '2.5']),
            'ship_dates': ('promised_ship_date', ['2026-01-14T00:00:00', None]),
            'draft_schedules': ('shipping_draft_qty', ['3']),
            'requisitions': ('requisition_header_id', ['700', '700']),
            'sales_orders': ('sales_order_number', ['SO-12345', 'SO-12346']), 'asns': ('asn_number', ['ASN-900']),
        }),
        'asn': ('ASN-900', {
            'header': ('asn_number', ['ASN-900']), 'lines': ('shipment_line_id', ['301']),
            'purchase_orders': ('purchase_order_number', ['PO-67890']), 'sales_orders': ('sales_order_number', ['SO-12345']),
        }),
    }
    for entity, (number, views) in scenarios.items():
        for view, (field, expected) in views.items():
            tool = ENTITY_TOOLS[entity]
            arguments = {'reference_number': number, 'view': view}
            result = await call_lookup(client, tool, arguments)
            assert result['status'] == 'ok' and result['view'] == view, result
            assert [record[field] for record in result['records']] == expected, result
            assert result['next_cursor'] is None, result
            if view == 'header':
                assert len(result['records'][0]) == 3, result
            page = await call_lookup(client, tool, {**arguments, 'limit': 1})
            assert [record[field] for record in page['records']] == expected[:1], page
            assert bool(page['next_cursor']) == (len(expected) > 1), page
            if page['next_cursor']:
                last = await call_lookup(client, tool, {**arguments, 'limit': 1, 'cursor': page['next_cursor']})
                assert [record[field] for record in last['records']] == expected[1:], last
                assert last['next_cursor'] is None, last
                wrong_view = await call_lookup(client, tool, {
                    **arguments, 'view': 'header', 'cursor': page['next_cursor'],
                })
                assert wrong_view['status'] == 'invalid_input', wrong_view
                wrong_reference = await call_lookup(client, tool, {
                    **arguments, 'reference_number': 'MISSING', 'cursor': page['next_cursor'],
                })
                assert wrong_reference['status'] == 'invalid_input', wrong_reference
    empty = await call_lookup(client, 'get_sales_order', {'reference_number': 'SO-12346', 'view': 'asns'})
    assert empty['status'] == 'no_matches' and not empty['records'], empty
    invalid = await client.call_tool('get_purchase_order', {'reference_number': 'PO-67890', 'view': 'lines'})
    assert invalid.is_error
    invalid_limit = await client.call_tool('get_purchase_order', {'reference_number': 'PO-67890', 'limit': 101})
    assert invalid_limit.is_error
    invalid_cursor = await call_lookup(client, 'get_purchase_order', {'reference_number': 'PO-67890', 'cursor': '!!!'})
    assert invalid_cursor['status'] == 'invalid_input', invalid_cursor
    failure = await call_lookup(client, 'get_asn', {'reference_number': 'DB-FAILURE'})
    assert failure['status'] == 'database_error' and not failure['records'], failure
    print('Entity fixture checks passed for all 17 views, pagination, invalid inputs, and database failure.')


async def check_fixtures(client):
    # Exercise the public MCP endpoint with the same client used for live lookups.
    sales = await lookup(client, 'sales_order', 'SO-12345')
    assert sales['status'] == 'ok'
    shipped, waiting = sales['orders'][0]['fulfillment_lines']
    assert len(shipped['po_schedules'][0]['asns']) == 1
    assert waiting['po_schedules'] == []
    po = await lookup(client, 'purchase_order', 'PO-67890')
    assert [order['order_number'] for order in po['orders']] == ['SO-12345', 'SO-12346']
    assert po['orders'][1]['fulfillment_lines'][0]['po_schedules'][0]['asns'] == []
    asn = await lookup(client, 'asn', 'ASN-900')
    assert asn['orders'] == sales['orders']
    empty = await lookup(client, 'sales_order', 'MISSING')
    assert empty['status'] == 'no_matches' and empty['orders'] == []
    invalid = await lookup(client, 'sales_order', '  ')
    assert invalid['status'] == 'invalid_input' and invalid['orders'] == []
    rejected = await client.call_tool(TOOL_NAME, {'reference_type': 'other', 'reference_number': '1'})
    assert rejected.is_error
    failure = await lookup(client, 'sales_order', 'DB-FAILURE')
    assert failure['status'] == 'database_error' and failure['orders'] == []
    print('Fixture checks passed for all three references, partial data, empty results, invalid input, and database failure.')
    return po


async def run(args):
    async with Client(args.url) as client:
        # Check discovery and the advertised output schema before issuing a tool call.
        listed = await client.list_tools()
        tools = {tool.name: tool for tool in listed.tools}
        if TOOL_NAME not in tools or tools[TOOL_NAME].output_schema is None:
            raise RuntimeError('The lookup tool or its output schema is missing.')
        print('MCP tools:', ', '.join(tools))
        if args.fixtures:
            result = await check_fixtures(client)
            assert all(tools[name].output_schema for name in ENTITY_TOOLS.values())
            await check_entity_fixtures(client)
        elif args.entity:
            pagination = {key: value for key, value in {'limit': args.limit, 'cursor': args.cursor}.items()
                          if value is not None}
            result = await call_lookup(client, ENTITY_TOOLS[args.entity], {
                'reference_number': args.reference_number, 'view': args.view, **pagination,
            })
        else:
            result = await lookup(client, args.reference_type, args.reference_number)
        print(json.dumps(result, indent=2))
        return 0 if result['status'] == 'ok' else 1


def main():
    parser = argparse.ArgumentParser(description='Discover and call the lookup over MCP Streamable HTTP.')
    parser.add_argument('--url', default='http://127.0.0.1:8000/mcp')
    parser.add_argument('--fixtures', action='store_true')
    lookup_mode = parser.add_mutually_exclusive_group()
    lookup_mode.add_argument('--reference-type', choices=ENTITY_TOOLS)
    lookup_mode.add_argument('--entity', choices=ENTITY_TOOLS)
    parser.add_argument('--view', default='header')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--cursor')
    parser.add_argument('--reference-number')
    args = parser.parse_args()
    if not args.entity and (args.limit is not None or args.cursor is not None):
        parser.error('--limit and --cursor require --entity.')
    if not args.fixtures and (not (args.entity or args.reference_type) or args.reference_number is None):
        parser.error('Specify --fixtures or select --entity/--reference-type with --reference-number.')
    raise SystemExit(asyncio.run(run(args)))


if __name__ == '__main__':
    main()
