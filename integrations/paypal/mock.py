from datetime import datetime

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse


def mount(mock):
    app = mock.app
    invoices = "/v2/invoicing/invoices"

    def require(mapping, identifier):
        if identifier not in mapping:
            raise HTTPException(404)
        return mapping[identifier]

    def page(rows, number, size):
        return rows[(number-1)*size:number*size]

    @app.post(invoices, status_code=201)
    async def create_invoice(request: Request):
        state = mock.state(request)
        state.counters["invoice"] += 1
        identifier = f'INV-{state.counters["invoice"]}'
        state.invoices[identifier] = {"id":identifier,"status":"DRAFT", **await request.json()}
        return {"id":identifier,"href":invoices+"/"+identifier}

    @app.get(invoices)
    def list_invoices(request: Request, page: int=1, page_size: int=20):
        rows = list(mock.state(request).invoices.values())
        return {"items":rows[(page-1)*page_size:page*page_size], "total_items":len(rows)}

    @app.get(invoices+"/{invoice_id}")
    def invoice_details(request: Request, invoice_id: str):
        return require(mock.state(request).invoices, invoice_id)

    @app.post(invoices+"/{invoice_id}/send")
    def send_invoice(request: Request, invoice_id: str):
        invoice = require(mock.state(request).invoices, invoice_id)
        if invoice["status"] != "DRAFT":
            raise HTTPException(422)
        invoice["status"] = "SENT"
        mock.state(request).counters["send"] += 1
        return {"id":invoice_id,"status":"SENT"}

    @app.post(invoices+"/{invoice_id}/remind")
    def remind_invoice(request: Request, invoice_id: str):
        invoice = require(mock.state(request).invoices, invoice_id)
        if invoice["status"] != "SENT":
            raise HTTPException(422)
        mock.state(request).counters["remind"] += 1
        return {"id":invoice_id,"status":"SENT"}

    @app.post(invoices+"/{invoice_id}/cancel")
    def cancel_invoice(request: Request, invoice_id: str):
        invoice = require(mock.state(request).invoices, invoice_id)
        if invoice["status"] != "SENT":
            raise HTTPException(422)
        invoice["status"] = "CANCELLED"
        return {"id":invoice_id,"status":"CANCELLED"}

    @app.get("/v1/reporting/transactions")
    def transactions(start_date: datetime, end_date: datetime, page: int=1, page_size: int=100,
                     transaction_currency: str|None=None, transaction_status: str|None=None):
        if not 0 <= (end_date-start_date).total_seconds() <= 31*86400:
            raise HTTPException(422)
        rows = [{"transaction_info":{"transaction_id":f"TX-{index}","transaction_status":"S",
                "transaction_event_code":event,"transaction_amount":{"currency_code":currency,"value":value},
                "transaction_initiation_date":f"2026-11-{index+1:02}T12:00:00Z"}}
                for index,(currency,value,event) in enumerate([
                    ("USD","50.00","T0006"),("USD","25.00","T0006"),("USD","-5.00","T1107"),
                    ("EUR","20.00","T0006")],1)
                if start_date <= datetime.fromisoformat(f"2026-11-{index+1:02}T12:00:00+00:00") <= end_date
                and (transaction_currency is None or transaction_currency == currency)
                and (transaction_status is None or transaction_status == "S")]
        return {"transaction_details":rows[(page-1)*page_size:page*page_size],"page":page,
                "total_items":len(rows),"total_pages":(len(rows)+page_size-1)//page_size,
                "last_refreshed_datetime":"2026-12-01T03:00:00Z"}

    @app.get("/v1/reporting/balances")
    def balance():
        return {"balances":[{"currency":"USD","available_balance":{"value":"500.00","currency_code":"USD"}}]}

    dispute = {"dispute_id":"PP-D-DEMO","disputed_transaction_id":"TX-1",
               "dispute_state":"REQUIRED_ACTION","status":"WAITING_FOR_SELLER_RESPONSE"}

    @app.get("/v1/customer/disputes")
    def disputes(disputed_transaction_id: str|None=None, dispute_state: str|None=None,
                 page: int=1, page_size: int=10):
        matches = disputed_transaction_id in (None,dispute["disputed_transaction_id"]) and (
            not dispute_state or dispute["dispute_state"] in dispute_state.split(","))
        return {"items":[dispute] if matches and page==1 else []}

    @app.get("/v1/customer/disputes/{dispute_id}")
    def dispute_details(dispute_id: str):
        if dispute_id != dispute["dispute_id"]:
            raise HTTPException(404)
        return dispute

    orders = "/v2/checkout/orders"

    @app.post(orders, status_code=201)
    async def create_order(request: Request):
        state = mock.state(request)
        key = request.headers.get("PayPal-Request-Id")
        if key and key in state.receipts:
            return state.receipts[key]
        state.counters["order"] += 1
        identifier = f'ORDER-{state.counters["order"]}'
        order = state.orders[identifier] = {"id":identifier,"status":"CREATED", **await request.json()}
        if key:
            state.receipts[key] = order
        return order

    @app.get(orders+"/{order_id}")
    def order_details(request: Request, order_id: str):
        return require(mock.state(request).orders, order_id)

    @app.post(orders+"/{order_id}/capture")
    def capture_order(request: Request, order_id: str):
        order = require(mock.state(request).orders, order_id)
        if order["status"] != "APPROVED":
            raise HTTPException(422)
        order["status"] = "COMPLETED"
        mock.state(request).counters["capture"] += 1
        return order

    @app.get("/v2/payments/captures/{capture_id}")
    def capture_details(request: Request, capture_id: str):
        return require(mock.state(request).capture, capture_id)

    @app.post("/v2/payments/captures/{capture_id}/refund", status_code=201)
    async def refund(request: Request, capture_id: str):
        state = mock.state(request)
        capture = require(state.capture, capture_id)
        if capture["status"] != "COMPLETED":
            raise HTTPException(422)
        capture["status"] = "REFUNDED"
        state.counters["refund"] += 1
        return {"id":f'REFUND-{state.counters["refund"]}',"status":"COMPLETED","capture_id":capture_id}

    @app.post("/v1/payments/payouts",status_code=201)
    async def create_payout(request: Request):
        state = mock.state(request)
        body = await request.json()
        state.counters["payout"] += 1
        identifier = f'PAYOUT-{state.counters["payout"]}'
        payout = {"batch_header":{"payout_batch_id":identifier,"batch_status":"PENDING",
                                  "sender_batch_header":body["sender_batch_header"]},"items":body["items"]}
        state.payouts[identifier] = payout
        return payout

    @app.get("/v1/payments/payouts/{payout_batch_id}")
    def payout_details(request: Request, payout_batch_id: str, page: int=1, page_size: int=20):
        payout = require(mock.state(request).payouts,payout_batch_id)
        return {**payout,"items":payout["items"][(page-1)*page_size:page*page_size]}
