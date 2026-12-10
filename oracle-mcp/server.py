import argparse
import logging
from pathlib import Path
import sys
from time import perf_counter

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import ValidationError

from entity_lookup import (
    AsnRow, AsnView, CursorPosition, DEFAULT_PAGE_LIMIT, EntityLookupResult, ExactReference,
    PageCursor, PageLimit, PurchaseOrderRow, PurchaseOrderView, SalesOrderRow, SalesOrderView,
    VIEW_ROWS, read_page,
)
from lookup import LookupResult, ReferenceType, ResultTooLarge, group_orders
from test.fixtures import FixtureLookupError, fetch_fixture_rows, fixture_entity_sources

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drop_ship_observability import STORE, elapsed_ms


LOGGER = logging.getLogger(__name__)


def create_server(fetch_rows, entity_sources):
    mcp = MCPServer('drop-ship-orders')

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    def find_drop_ship_orders(reference_type: ReferenceType, reference_number: str) -> LookupResult:
        """Find drop-ship sales orders by exact sales order, purchase order, or ASN number.

        Returns the current drop-ship fulfillment lines, linked PO schedules, and ASNs
        for each matching order. A purchase order or ASN can match multiple orders.
        """
        reference_number = reference_number.strip()
        reference = {'reference_type': reference_type, 'reference_number': reference_number}
        if not reference_number or len(reference_number) > 50:
            reference['reference_number'] = reference_number[:50]
            return LookupResult(status='invalid_input', **reference,
                                message='Provide a reference number of 1 to 50 characters.')
        started = perf_counter()
        outcome = 'tool_error'
        try:
            with fetch_rows(reference_type, reference_number) as rows:
                orders = group_orders(rows)
            outcome = 'ok' if orders else 'no_matches'
        except ResultTooLarge:
            outcome = 'too_many_matches'
            return LookupResult(status='too_many_matches', **reference,
                                message='The result is too large. Try a more specific reference.')
        except (FixtureLookupError, KeyError, TypeError, ValidationError) as error:
            outcome = 'database_error'
            LOGGER.error('Fixture lookup failed (%s).', type(error).__name__)
            return LookupResult(status='database_error', **reference,
                                message='The sample lookup could not be completed.')
        finally:
            STORE.record_lookup('fixture', reference_type, outcome, elapsed_ms(started))
        return LookupResult(status='ok' if orders else 'no_matches', **reference, orders=orders)

    register_entity_tools(mcp, entity_sources)
    return mcp


def register_entity_tools(mcp, entity_sources):
    sales_result = EntityLookupResult[SalesOrderView, SalesOrderRow]
    purchase_result = EntityLookupResult[PurchaseOrderView, PurchaseOrderRow]
    asn_result = EntityLookupResult[AsnView, AsnRow]

    def lookup_entity(reference_type, reference_number, view, limit, cursor, result_model):
        started = perf_counter()
        outcome = 'tool_error'
        reference = {'reference_number': reference_number, 'view': view}
        try:
            try:
                after_id = CursorPosition.decode(cursor, reference_type, reference_number, view) if cursor else None
            except ValueError:
                outcome = 'invalid_input'
                return result_model(status=outcome, message='Use a cursor returned for this exact lookup.', **reference)
            row_model = VIEW_ROWS[reference_type][view]
            with entity_sources[reference_type](view, reference_number, after_id, limit) as rows:
                records, has_more = read_page(rows, row_model, limit)
            outcome = 'ok' if records else 'no_matches'
            next_cursor = None
            if has_more:
                next_cursor = CursorPosition(
                    reference_type=reference_type, reference_number=reference_number, view=view,
                    after_id=int(getattr(records[-1], row_model.page_key)),
                ).encode()
            return result_model(status=outcome, records=records, next_cursor=next_cursor, **reference)
        except (FixtureLookupError, KeyError, TypeError, ValidationError) as error:
            outcome = 'database_error'
            LOGGER.error('Fixture entity lookup failed (%s).', type(error).__name__)
            return result_model(status=outcome, message='The sample lookup could not be completed.', **reference)
        finally:
            STORE.record_lookup('fixture', reference_type, outcome, elapsed_ms(started))

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    def get_sales_order(
        reference_number: ExactReference, view: SalesOrderView = 'header',
        limit: PageLimit = DEFAULT_PAGE_LIMIT, cursor: PageCursor | None = None,
    ) -> EntityLookupResult[SalesOrderView, SalesOrderRow]:
        """Read a drop-ship sales order by its exact order number.

        Use header for the sales order status, lines for fulfillment line status or quantity,
        line_details for ship set, remnant flag, shipped quantity, or root parent fulfillment line,
        purchase_orders for linked POs, and asns for linked shipment notices.
        Pass next_cursor from the previous result as cursor to get the next page.
        """
        return lookup_entity('sales_order', reference_number, view, limit, cursor, sales_result)

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    def get_purchase_order(
        reference_number: ExactReference, view: PurchaseOrderView = 'header',
        limit: PageLimit = DEFAULT_PAGE_LIMIT, cursor: PageCursor | None = None,
    ) -> EntityLookupResult[PurchaseOrderView, PurchaseOrderRow]:
        """Read a drop-ship purchase order by its exact PO number.

        Use header for the procurement document status, schedules for PO lines and linked
        drop-ship schedules, sales_orders for linked sales orders, and asns for linked notices.
        Use schedule_details for the live schedule status or shipping and PO line quantities,
        ship_dates for the requested and supplier-promised ship dates,
        draft_schedules for draft changes or cancellation flags, and requisitions for linked requisitions.
        Pass next_cursor from the previous result as cursor to get the next page.
        """
        return lookup_entity('purchase_order', reference_number, view, limit, cursor, purchase_result)

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    def get_asn(
        reference_number: ExactReference, view: AsnView = 'header',
        limit: PageLimit = DEFAULT_PAGE_LIMIT, cursor: PageCursor | None = None,
    ) -> EntityLookupResult[AsnView, AsnRow]:
        """Read a supplier drop-ship ASN by its exact shipment notice number.

        Use header for its shipped date, lines for the linked drop-ship shipment lines,
        purchase_orders for linked POs, and sales_orders for linked sales orders.
        Pass next_cursor from the previous result as cursor to get the next page.
        """
        return lookup_entity('asn', reference_number, view, limit, cursor, asn_result)


def main():
    parser = argparse.ArgumentParser(description='Run the synthetic drop-ship MCP service.')
    parser.add_argument('--fixture', action='store_true', help='Use synthetic records (the default).')
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    create_server(fetch_fixture_rows, fixture_entity_sources()).run(
        transport='streamable-http', host='127.0.0.1', port=args.port,
        stateless_http=True, json_response=True,
    )


if __name__ == '__main__':
    main()
