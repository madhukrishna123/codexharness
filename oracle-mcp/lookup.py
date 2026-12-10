from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


ReferenceType = Literal['sales_order', 'purchase_order', 'asn']
LookupStatus = Literal['ok', 'no_matches', 'invalid_input', 'database_error', 'too_many_matches']
MAX_ROWS = 5_000


class Asn(BaseModel):
    shipment_line_id: str
    asn_number: str
    shipped_date: datetime | None


class PoSchedule(BaseModel):
    schedule_id: str
    po_number: str
    schedule_number: int
    asns: list[Asn] = Field(default_factory=list)


class FulfillmentLine(BaseModel):
    fulfillment_line_id: str
    line_number: int
    status_code: str
    ordered_quantity: Decimal | None
    ordered_uom: str | None
    po_schedules: list[PoSchedule] = Field(default_factory=list)


class Order(BaseModel):
    order_id: str
    order_number: str
    status_code: str
    fulfillment_lines: list[FulfillmentLine] = Field(default_factory=list)


class LookupResult(BaseModel):
    status: LookupStatus
    reference_type: ReferenceType
    reference_number: str
    orders: list[Order] = Field(default_factory=list)
    message: str | None = None


class ResultTooLarge(Exception):
    pass


def group_orders(rows: Iterable[dict]) -> list[Order]:
    # Each ASN can produce a cursor row that repeats its order, line, and PO schedule.
    orders = {}
    lines = {}
    schedules = {}
    shipment_keys = set()
    for count, row in enumerate(rows, start=1):
        if count > MAX_ROWS:
            raise ResultTooLarge

        order_id = str(row['ORDER_ID'])
        if order_id not in orders:
            orders[order_id] = Order(
                order_id=order_id, order_number=row['ORDER_NUMBER'],
                status_code=row['ORDER_STATUS_CODE'],
            )
        order = orders[order_id]

        line_id = str(row['FULFILLMENT_LINE_ID'])
        line_key = (order_id, line_id)
        if line_key not in lines:
            lines[line_key] = FulfillmentLine(
                fulfillment_line_id=line_id, line_number=row['FULFILLMENT_LINE_NUMBER'],
                status_code=row['FULFILLMENT_STATUS_CODE'],
                ordered_quantity=row['ORDERED_QTY'], ordered_uom=row['ORDERED_UOM'],
            )
            order.fulfillment_lines.append(lines[line_key])
        # Keep a fulfillment line even while it is waiting for a PO schedule.
        if row['PO_SCHEDULE_ID'] is None:
            continue

        schedule_id = str(row['PO_SCHEDULE_ID'])
        schedule_key = (*line_key, schedule_id)
        if schedule_key not in schedules:
            schedules[schedule_key] = PoSchedule(
                schedule_id=schedule_id, po_number=row['PO_NUMBER'],
                schedule_number=row['PO_SCHEDULE_NUMBER'],
            )
            lines[line_key].po_schedules.append(schedules[schedule_key])
        # Keep a schedule with an empty ASN list until a shipment is linked.
        if row['SHIPMENT_LINE_ID'] is None:
            continue

        shipment_line_id = str(row['SHIPMENT_LINE_ID'])
        shipment_key = (*schedule_key, shipment_line_id)
        if shipment_key not in shipment_keys:
            shipment_keys.add(shipment_key)
            schedules[schedule_key].asns.append(Asn(
                shipment_line_id=shipment_line_id, asn_number=row['ASN_NUMBER'],
                shipped_date=row['ASN_SHIPPED_DATE'],
            ))

    return list(orders.values())
