from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal

from entity_lookup import VIEW_ROWS


class FixtureLookupError(RuntimeError):
    pass


def sample_row(order_id, line_id, schedule_id=None, shipment_line_id=None):
    # Match the flat cursor columns so the fixture exercises real response grouping.
    return {
        'ORDER_ID': order_id, 'ORDER_NUMBER': f'SO-{order_id}', 'ORDER_STATUS_CODE': 'OPEN',
        'FULFILLMENT_LINE_ID': line_id, 'FULFILLMENT_LINE_NUMBER': 1,
        'FULFILLMENT_STATUS_CODE': 'AWAIT_SHIP', 'ORDERED_QTY': Decimal('2.5'), 'ORDERED_UOM': 'EA',
        'PO_SCHEDULE_ID': schedule_id, 'PO_NUMBER': 'PO-67890' if schedule_id else None,
        'PO_SCHEDULE_NUMBER': 1 if schedule_id else None, 'SHIPMENT_LINE_ID': shipment_line_id,
        'ASN_NUMBER': 'ASN-900' if shipment_line_id else None,
        'ASN_SHIPPED_DATE': datetime(2026, 1, 15, 12) if shipment_line_id else None,
    }


@contextmanager
def fetch_fixture_rows(reference_type, reference_number):
    if reference_number == 'DB-FAILURE':
        raise FixtureLookupError('Fixture database failure')
    shipped = sample_row(12345, 101, 201, 301)
    # Include a duplicate row, a line without a PO, and a PO without an ASN.
    matching_orders = {
        ('sales_order', 'SO-12345'): [shipped, shipped, sample_row(12345, 102)],
        ('purchase_order', 'PO-67890'): [shipped, sample_row(12345, 102), sample_row(12346, 103, 202)],
        ('asn', 'ASN-900'): [shipped, sample_row(12345, 102)],
    }
    yield iter(matching_orders.get((reference_type, reference_number), []))


def project_entity(row, projection):
    if projection == 'sales_order':
        return dict(sales_order_id=row['ORDER_ID'], sales_order_number=row['ORDER_NUMBER'],
                    sales_order_status=row['ORDER_STATUS_CODE'])
    if projection in ('fulfillment_line', 'line_details'):
        result = dict(fulfillment_line_id=row['FULFILLMENT_LINE_ID'], sales_order_number=row['ORDER_NUMBER'],
                      line_number=row['FULFILLMENT_LINE_NUMBER'], fulfillment_status=row['FULFILLMENT_STATUS_CODE'],
                      ordered_quantity=row['ORDERED_QTY'], ordered_uom=row['ORDERED_UOM'])
        if projection == 'line_details':
            result.update(ship_set_name='SHIP-SET-1', remnant_flag='N', shipped_qty=None,
                          root_parent_fulfill_line_id=None)
        return result
    if projection in ('purchase_order', 'schedule', 'schedule_details', 'ship_dates', 'draft_schedule', 'requisition') and row['PO_SCHEDULE_ID'] is None:
        return None
    if projection == 'purchase_order':
        return dict(purchase_order_id=42, purchase_order_number=row['PO_NUMBER'], purchase_order_status='OPEN')
    if projection in ('schedule', 'schedule_details'):
        result = dict(purchase_order_number=row['PO_NUMBER'], schedule_id=row['PO_SCHEDULE_ID'],
                      po_line_number=1 if row['PO_SCHEDULE_ID'] == 201 else 2,
                      schedule_number=row['PO_SCHEDULE_NUMBER'], schedule_quantity=row['ORDERED_QTY'])
        if projection == 'schedule_details':
            result.update(schedule_status='OPEN', shipping_qty=Decimal('2.5'), po_line_qty=Decimal('2.5'))
        return result
    if projection == 'draft_schedule':
        if row['PO_SCHEDULE_ID'] != 201:
            return None
        return dict(line_location_id=201, entity_change_type_code='U', shipment_num=1, po_line_id=51,
                    shipping_draft_qty=Decimal('3'), cancel_backing_req_flag=None, cancel_flag='N')
    if projection == 'ship_dates':
        schedule_id = row['PO_SCHEDULE_ID']
        return dict(purchase_order_number=row['PO_NUMBER'], schedule_id=schedule_id,
                    po_line_number=1 if schedule_id == 201 else 2, schedule_number=row['PO_SCHEDULE_NUMBER'],
                    requested_ship_date=datetime(2026, 1, 13),
                    promised_ship_date=datetime(2026, 1, 14) if schedule_id == 201 else None)
    if projection == 'requisition':
        return dict(requisition_line_id=row['PO_SCHEDULE_ID'] + 200, requisition_header_id=700,
                    po_line_id=row['PO_SCHEDULE_ID'] - 150)
    if row['SHIPMENT_LINE_ID'] is None:
        return None
    if projection == 'asn':
        return dict(asn_id=90, asn_number=row['ASN_NUMBER'], shipped_date=row['ASN_SHIPPED_DATE'])
    return dict(asn_number=row['ASN_NUMBER'], shipment_line_id=row['SHIPMENT_LINE_ID'], shipment_line_number=1,
                shipped_quantity=row['ORDERED_QTY'], po_schedule_id=row['PO_SCHEDULE_ID'])


def fixture_entity_sources():
    keys = {'sales_order': 'ORDER_NUMBER', 'purchase_order': 'PO_NUMBER', 'asn': 'ASN_NUMBER'}
    projections = {
        'sales_order': {'header': 'sales_order', 'lines': 'fulfillment_line',
                        'line_details': 'line_details',
                        'purchase_orders': 'purchase_order', 'asns': 'asn'},
        'purchase_order': {'header': 'purchase_order', 'schedules': 'schedule',
                           'schedule_details': 'schedule_details', 'draft_schedules': 'draft_schedule',
                           'ship_dates': 'ship_dates', 'requisitions': 'requisition',
                           'sales_orders': 'sales_order', 'asns': 'asn'},
        'asn': {'header': 'asn', 'lines': 'shipment_line',
                'purchase_orders': 'purchase_order', 'sales_orders': 'sales_order'},
    }

    def source(entity):
        @contextmanager
        def fetch(view, reference_number, after_id, limit):
            if reference_number == 'DB-FAILURE':
                raise FixtureLookupError('Fixture database failure')
            page_key = VIEW_ROWS[entity][view].page_key
            with fetch_fixture_rows('purchase_order', 'PO-67890') as rows:
                records = {}
                for row in rows:
                    if row[keys[entity]] == reference_number:
                        projected = project_entity(row, projections[entity][view])
                        if projected is not None:
                            record_id = projected[page_key]
                            if after_id is None or record_id > after_id:
                                records[record_id] = projected
            yield (records[key] for key in sorted(records)[:limit + 1])

        return fetch

    return {entity: source(entity) for entity in keys}
