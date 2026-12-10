import base64
from datetime import datetime
from decimal import Decimal
from itertools import islice
from typing import Annotated, ClassVar, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from lookup import LookupStatus


ExactReference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
PageLimit = Annotated[int, Field(ge=1, le=100, description='Maximum records in this page')]
PageCursor = Annotated[str, StringConstraints(min_length=1, max_length=1024)]
DEFAULT_PAGE_LIMIT = 50
SalesOrderView = Literal['header', 'lines', 'line_details', 'purchase_orders', 'asns']
PurchaseOrderView = Literal[
    'header', 'schedules', 'schedule_details', 'ship_dates', 'draft_schedules', 'requisitions',
    'sales_orders', 'asns',
]
AsnView = Literal['header', 'lines', 'purchase_orders', 'sales_orders']


class EntityRow(BaseModel):
    model_config = ConfigDict(extra='forbid')
    page_key: ClassVar[str]


class SalesOrderHeader(EntityRow):
    page_key = 'sales_order_id'
    sales_order_id: str
    sales_order_number: str
    sales_order_status: str | None = Field(description='Order Management sales order header status')


class SalesOrderLine(EntityRow):
    page_key = 'fulfillment_line_id'
    fulfillment_line_id: str
    sales_order_number: str
    line_number: int
    fulfillment_status: str | None = Field(description='Status of this fulfillment line')
    ordered_quantity: Decimal | None
    ordered_uom: str | None


class SalesOrderLineDetails(SalesOrderLine):
    ship_set_name: str | None
    remnant_flag: str | None
    shipped_qty: Decimal | None
    root_parent_fulfill_line_id: str | None


class PurchaseOrderHeader(EntityRow):
    page_key = 'purchase_order_id'
    purchase_order_id: str
    purchase_order_number: str
    purchase_order_status: str | None = Field(description='Oracle Procurement purchase order document status')


class PurchaseOrderSchedule(EntityRow):
    page_key = 'schedule_id'
    purchase_order_number: str
    schedule_id: str
    po_line_number: int
    schedule_number: int
    schedule_quantity: Decimal | None


class PurchaseOrderScheduleDetails(PurchaseOrderSchedule):
    schedule_status: str | None
    shipping_qty: Decimal | None
    po_line_qty: Decimal | None


class PurchaseOrderShipDates(EntityRow):
    page_key = 'schedule_id'
    purchase_order_number: str
    schedule_id: str
    po_line_number: int
    schedule_number: int
    requested_ship_date: datetime | None = Field(description="Date the buyer requests shipment")
    promised_ship_date: datetime | None = Field(description="Date the supplier promises shipment")


class PurchaseOrderDraftSchedule(EntityRow):
    page_key = 'line_location_id'
    line_location_id: str
    entity_change_type_code: str | None
    shipment_num: int | None
    po_line_id: str
    shipping_draft_qty: Decimal | None
    cancel_backing_req_flag: str | None
    cancel_flag: str | None


class PurchaseOrderRequisition(EntityRow):
    page_key = 'requisition_line_id'
    requisition_line_id: str
    requisition_header_id: str
    po_line_id: str


class AsnHeader(EntityRow):
    page_key = 'asn_id'
    asn_id: str
    asn_number: str
    shipped_date: datetime | None = Field(description='Shipment date recorded on the ASN header')


class AsnLine(EntityRow):
    page_key = 'shipment_line_id'
    asn_number: str
    shipment_line_id: str
    shipment_line_number: int
    shipped_quantity: Decimal | None
    po_schedule_id: str | None


SalesOrderRow = SalesOrderHeader | SalesOrderLineDetails | SalesOrderLine | PurchaseOrderHeader | AsnHeader
PurchaseOrderRow = (PurchaseOrderHeader | PurchaseOrderScheduleDetails | PurchaseOrderSchedule
                    | PurchaseOrderShipDates | PurchaseOrderDraftSchedule | PurchaseOrderRequisition
                    | SalesOrderHeader | AsnHeader)
AsnRow = AsnHeader | AsnLine | PurchaseOrderHeader | SalesOrderHeader

VIEW_ROWS = {
    'sales_order': {'header': SalesOrderHeader, 'lines': SalesOrderLine,
                    'line_details': SalesOrderLineDetails,
                    'purchase_orders': PurchaseOrderHeader, 'asns': AsnHeader},
    'purchase_order': {'header': PurchaseOrderHeader, 'schedules': PurchaseOrderSchedule,
                       'schedule_details': PurchaseOrderScheduleDetails, 'ship_dates': PurchaseOrderShipDates,
                       'draft_schedules': PurchaseOrderDraftSchedule,
                       'requisitions': PurchaseOrderRequisition,
                       'sales_orders': SalesOrderHeader, 'asns': AsnHeader},
    'asn': {'header': AsnHeader, 'lines': AsnLine,
            'purchase_orders': PurchaseOrderHeader, 'sales_orders': SalesOrderHeader},
}

View = TypeVar('View')
Row = TypeVar('Row')


class EntityLookupResult(BaseModel, Generic[View, Row]):
    status: LookupStatus
    reference_number: str
    view: View
    records: list[Row] = Field(default_factory=list)
    next_cursor: str | None = Field(default=None, description='Pass as cursor with the same reference and view for the next page')
    message: str | None = None


class CursorPosition(BaseModel):
    reference_type: Literal['sales_order', 'purchase_order', 'asn']
    reference_number: ExactReference
    view: str
    after_id: Annotated[int, Field(gt=-(10 ** 38), lt=10 ** 38, strict=True)]

    def encode(self):
        return base64.urlsafe_b64encode(self.model_dump_json().encode()).decode()

    @classmethod
    def decode(cls, cursor, reference_type, reference_number, view):
        try:
            position = cls.model_validate_json(base64.b64decode(cursor, altchars=b'-_', validate=True))
        except ValueError as error:
            raise ValueError('Invalid cursor.') from error
        if (position.reference_type, position.reference_number, position.view) != (reference_type, reference_number, view):
            raise ValueError('The cursor belongs to a different lookup.')
        return position.after_id


def read_page(rows, row_model, limit):
    rows = iter(rows)
    records = []
    id_fields = {name for name in row_model.model_fields if name.endswith('_id')}
    for row in islice(rows, limit):
        values = {name.lower(): value for name, value in row.items()}
        for name in id_fields:
            if values.get(name) is not None:
                values[name] = str(values[name])
        records.append(row_model.model_validate(values))
    has_more = next(rows, None) is not None
    return records, has_more
