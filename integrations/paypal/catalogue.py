"""Reviewed PayPal contracts and the inert inventory from PayPal's backup."""
import json
from pathlib import Path

from toolscale.registry import Tool, normalized_route

INVENTORY = Path(__file__).with_name("inventory.json")
ID = {"type": "string", "pattern": "^[a-zA-Z0-9_-]{1,80}$"}
TEXT = {"type": "string", "minLength": 1, "maxLength": 240}
EMAIL = {"type": "string", "format": "email", "maxLength": 254}
MONEY = {"type": "string", "pattern": "^[0-9]{1,10}(\\.[0-9]{1,2})?$"}
CURRENCY = {"type": "string", "pattern": "^[A-Z]{3}$"}
PAGE = {"type": "integer", "minimum": 1, "maximum": 500}
DATE = {"type": "string", "format": "date-time"}
DISPUTE_STATES = ("REQUIRED_ACTION", "REQUIRED_OTHER_PARTY_ACTION", "UNDER_PAYPAL_REVIEW",
                  "RESOLVED", "OPEN_INQUIRIES", "APPEALABLE")
STATE_PATTERN = "(" + "|".join(DISPUTE_STATES) + ")"
OBJECT = {"type": "object"}


def obj(required=(), **properties):
    return {"type": "object", "properties": properties, "required": list(required),
            "additionalProperties": False}


def array(item):
    return {"type": "array", "items": item, "maxItems": 500}


def result(*required):
    return {"type": "object", "required": list(required)}


# Operator vocabulary used for retrieval. Keep aliases separate from the wire contract.
SEARCH_ALIASES = {
    ("GET", "/v1/reporting/balances"): ["available funds", "merchant wallet cash", "account balance breakdown", "cash on hand"],
    ("GET", "/v1/reporting/transactions"): ["gross sales revenue", "completed payment receipts", "date range sales volume report", "transaction activity by currency"],
    ("GET", "/v1/customer/disputes"): ["open buyer claims", "find unresolved chargeback", "search by merchant transaction reference"],
    ("GET", "/v1/customer/disputes/{}"): ["inspect a known dispute case", "claim case status", "dispute details by case ID"],
    ("POST", "/v2/invoicing/invoices"): ["prepare a billing draft", "new invoice line item recipient email", "draft without notifying"],
    ("POST", "/v2/invoicing/invoices/{}/send"): ["deliver existing billing draft", "issue invoice to recipient", "email saved invoice to customer"],
    ("GET", "/v2/invoicing/invoices/{}"): ["invoice status", "inspect existing billing record by invoice ID", "check whether draft sent or paid"],
    ("GET", "/v2/invoicing/invoices"): ["browse billing invoices", "invoice listing", "merchant invoice index"],
    ("POST", "/v2/invoicing/invoices/{}/remind"): ["chase outstanding invoice", "payment reminder for already sent invoice"],
    ("POST", "/v2/invoicing/invoices/{}/cancel"): ["void existing sent invoice", "withdraw customer bill"],
    ("GET", "/v2/checkout/orders/{}"): ["checkout approval state", "buyer order status"],
    ("POST", "/v2/checkout/orders/{}/capture"): ["collect approved checkout funds", "settle approved buyer order"],
    ("GET", "/v2/payments/captures/{}"): ["payment settlement record", "look up captured transaction"],
    ("POST", "/v2/payments/captures/{}/refund"): ["reverse captured payment", "return settled money to buyer"],
    ("GET", "/v1/payments/payouts/{}"): ["payout batch transfer progress", "current disbursement status"],
}


def catalogue():
    inventory = json.loads(INVENTORY.read_text())
    tools = [Tool.model_validate(item) for item in inventory["operations"]]
    by_route = {(tool.method, normalized_route(tool.path)): tool for tool in tools}

    def enable(method, path, description, arguments, response, *, sandbox=False,
               dependencies=None, reconcile=None, idempotency=None, pagination=None):
        original = by_route[method, normalized_route(path)]
        category = original.category.split(" / ")[0].lower().replace(" ", "_")
        effect = "read" if method == "GET" else "write"
        payload = original.model_dump()
        payload.update(path=path, description=description, arguments=arguments, response=response,
                       aliases=SEARCH_ALIASES.get((method, normalized_route(path)), []),
                       scopes=[f"{category}:{effect}"], effect=effect, reviewed=True, mock=True,
                       sandbox=sandbox, confirmed=effect == "write", auth="oauth_client_credentials",
                       dependencies=dependencies or {}, reconcile=reconcile, pagination=pagination)
        if idempotency:
            payload.update(idempotency_header="PayPal-Request-Id", idempotency_seconds=idempotency)
        by_route[method, normalized_route(path)] = Tool.model_validate(payload)

    base = "/v2/invoicing/invoices"
    invoice = obj(("detail", "primary_recipients", "items"),
        detail=obj(("currency_code",), currency_code=CURRENCY, invoice_number=ID),
        primary_recipients=array(obj(("billing_info",), billing_info=obj(("email_address",), email_address=EMAIL))),
        items=array(obj(("name", "quantity", "unit_amount"), name=TEXT,
                        quantity=MONEY, unit_amount=obj(("currency_code", "value"), currency_code=CURRENCY, value=MONEY))))
    enable("POST", base, "Create a customer billing invoice draft with recipient email and line items. Does not send.",
           obj(("body",), body=invoice), {"type": "object", "anyOf": [{"required": ["id"]}, {"required": ["href"]}]})
    enable("POST", base+"/{invoice_id}/send", "Send an existing draft invoice to its recipient. Does not create an invoice.",
           obj(("invoice_id",), invoice_id=ID, body=obj(send_to_recipient={"type": "boolean"})),
           {"type": ["object", "null"]}, dependencies={"invoice_id": "invoice"},
           reconcile={"path": base+"/{invoice_id}", "field": "status", "values": ["SENT", "PAID", "SCHEDULED"]})
    enable("GET", base+"/{invoice_id}", "Get the details and current status of one invoice by invoice ID.",
           obj(("invoice_id",), invoice_id=ID), result("id", "status"), sandbox=True)
    enable("GET", base, "List merchant billing invoices with page and page size. Includes draft and sent invoices.",
           obj(page=PAGE, page_size=PAGE), result("items"), sandbox=True,
           pagination={"page": "page", "size": "page_size", "items": "items"})
    enable("POST", base+"/{invoice_id}/remind", "Send a reminder about an already sent invoice.",
           obj(("invoice_id",), invoice_id=ID, body=obj(note=TEXT)), {"type": ["object", "null"]})
    enable("POST", base+"/{invoice_id}/cancel", "Cancel an invoice already sent to the customer.",
           obj(("invoice_id",), invoice_id=ID, body=obj(note=TEXT)), {"type": ["object", "null"]})
    enable("GET", "/v1/reporting/transactions",
           "List dated PayPal transaction activity, sales receipts and refund records for reporting. Paginated.",
           obj(("start_date", "end_date"), start_date=DATE,
               end_date={**DATE,"description":"Inclusive end of the requested UTC reporting period."},
               page=PAGE, page_size=PAGE,
               transaction_currency=CURRENCY, transaction_status={"type":"string","enum":["S","P","D","V"]}),
           result("transaction_details", "total_pages"), sandbox=True,
           pagination={"page":"page","size":"page_size","items":"transaction_details","total":"total_pages"})
    enable("GET", "/v1/reporting/balances", "Read available and total merchant account balances by currency, not sales volume.",
           obj(as_of_time=DATE, currency_code=CURRENCY), result("balances"), sandbox=True)
    dispute = "/v1/customer/disputes"
    enable("GET", dispute, "Find disputes by disputed transaction ID or dispute state. List open disputes with paging.",
           obj(disputed_transaction_id=ID, dispute_state={**TEXT,"pattern":"^"+STATE_PATTERN+"(,"+STATE_PATTERN+")*$",
               "description":"Optional comma-separated provider states. For open disputes use REQUIRED_ACTION,REQUIRED_OTHER_PARTY_ACTION,UNDER_PAYPAL_REVIEW,OPEN_INQUIRIES or omit the filter and inspect the returned state."},
               page=PAGE, page_size=PAGE), result("items"),
           sandbox=True, pagination={"page":"page","size":"page_size","items":"items"})
    enable("GET", dispute+"/{dispute_id}", "Read one dispute case, status and dispute amount by dispute ID.",
           obj(("dispute_id",), dispute_id=ID), result("dispute_id", "status"), sandbox=True)
    order = "/v2/checkout/orders"
    amount = obj(("currency_code", "value"), currency_code=CURRENCY, value=MONEY)
    enable("POST", order, "Create a buyer checkout order with purchase units. This does not send an invoice.",
           obj(("body",), body=obj(("intent", "purchase_units"),
               intent={"type":"string","enum":["CAPTURE","AUTHORIZE"]}, purchase_units=array(obj(("amount",), amount=amount)))),
           result("id", "status"), idempotency=21600)
    enable("GET", order+"/{order_id}", "Read one checkout order and payer approval status.",
           obj(("order_id",), order_id=ID), result("id", "status"), sandbox=True)
    enable("POST", order+"/{order_id}/capture", "Capture funds for an approved buyer checkout order.",
           obj(("order_id",), order_id=ID), result("id", "status"), dependencies={"order_id":"order"},
           reconcile={"path": order+"/{order_id}", "field":"status", "values":["COMPLETED"]})
    capture = "/v2/payments/captures/{capture_id}"
    enable("GET", capture, "Read a captured payment, captured amount and settlement status.",
           obj(("capture_id",), capture_id=ID), result("id", "status"), sandbox=True)
    enable("POST", capture+"/refund", "Refund a captured payment in full or for a specified partial amount.",
           obj(("capture_id",), capture_id=ID, body=obj(amount=amount)), result("id", "status"))
    payout = "/v1/payments/payouts"
    enable("POST", payout, "Send disbursements to recipients in a payout batch. Distinct from buyer checkout or an invoice.",
           obj(("body",), body=obj(("sender_batch_header", "items"), sender_batch_header=obj(("sender_batch_id",), sender_batch_id=ID),
               items=array(obj(("recipient_type", "receiver", "amount"), recipient_type={"const":"EMAIL"}, receiver=EMAIL,
                               amount=obj(("currency", "value"), currency=CURRENCY, value=MONEY))))),
           result("batch_header"))
    enable("GET", payout+"/{payout_batch_id}", "Read payout batch disbursement status and recipient items.",
           obj(("payout_batch_id",), payout_batch_id=ID, page=PAGE, page_size=PAGE), result("batch_header"), sandbox=True)
    return list(by_route.values())


DOCS = [
    ("https://developer.paypal.com/invoicing/reference/", "Draft and send",
     "Creating a draft invoice does not notify the customer. Send the draft through the send invoice operation using its invoice ID."),
    ("https://developer.paypal.com/api/transaction-search/v1/search-get", "Reporting limits",
     "List transactions accepts a maximum date range of 31 days. Transactions can take up to three hours to appear. Request fields and pages explicitly."),
    ("https://developer.paypal.com/api/rest/reference/idempotency/", "Idempotency",
     "PayPal supports request IDs for some write operations, with retention defined per endpoint. Verify support before relying on replay."),
    ("https://developer.paypal.com/api/customer-disputes/v1/disputes-list/", "List disputes",
     "List disputes supports filters for dispute state and disputed transaction ID. Current pagination uses page and page size."),
]
