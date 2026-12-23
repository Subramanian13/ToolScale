"""Deterministic, clearly labelled demonstration driver for a few exact prompts."""
import json

from .agent import Final, Turn

DEMO_INVOICE = "Send invoice INV-DEMO."
DEMO_CREATE_SEND = "Create and send a USD 50 consulting invoice to buyer@example.test."
DEMO_DISPUTE = "Is there an open dispute from user_123?"
DEMO_SALES = "Show gross completed sales for November 2026 UTC, by currency."
DEMO_DOCS = "When is a customer notified about an invoice?"
DEMO_BALANCE = "Show my PayPal balance."
PROMPTS = [DEMO_CREATE_SEND, DEMO_INVOICE, DEMO_DISPUTE, DEMO_SALES, DEMO_DOCS, DEMO_BALANCE]


def call(name, args, index):
    return Turn([{"type":"function_call","call_id":f"call_demo_{index}","name":name,
                  "arguments":json.dumps(args)}])


class DemoModel:
    async def turn(self, items, tools, max_output=1600):
        text = items[0]["content"]
        outputs = [json.loads(item["output"]) for item in items if item.get("type")=="function_call_output"]
        names = {tool["name"] for tool in tools}
        idx = len(items)
        if text == DEMO_DOCS:
            if not outputs:
                return call("search_knowledge",{"query":"invoice draft customer notification send"},idx)
            first = outputs[-1].get("data", [])
            evidence = [item["source"] for item in first if item["section"]=="Draft and send"]
            message = "The customer is notified when the draft invoice is sent."
            return Turn([],Final(status="completed" if evidence else "failed",message=message,evidence=evidence))
        plans = {
            DEMO_INVOICE:[("paypal_send_invoice","send existing draft invoice to customer",{"invoice_id":"INV-DEMO"})],
            DEMO_CREATE_SEND:[
                ("paypal_create_draft_invoice","create draft invoice for consulting with recipient and USD amount",
                 {"body":{"detail":{"currency_code":"USD"},
                          "primary_recipients":[{"billing_info":{"email_address":"buyer@example.test"}}],
                          "items":[{"name":"Consulting","quantity":"1",
                                    "unit_amount":{"currency_code":"USD","value":"50.00"}}]}}),
                ("paypal_send_invoice","send this existing PayPal draft invoice to its recipient",{}),
            ],
            DEMO_DISPUTE:[("directory_resolve_customer_transactions","directory resolve internal user to merchant transaction IDs",
                           {"customer_id":"user_123"}),
                          ("paypal_list_disputes","PayPal list open disputes by disputed transaction ID",
                           {"disputed_transaction_id":"TX-1","dispute_state":"REQUIRED_ACTION,REQUIRED_OTHER_PARTY_ACTION,UNDER_PAYPAL_REVIEW,OPEN_INQUIRIES"})],
            DEMO_SALES:[("paypal_list_transactions","PayPal reporting list dated sales transaction activity",
                         {"start_date":"2026-11-01T00:00:00Z","end_date":"2026-11-30T23:59:59Z"})],
            DEMO_BALANCE:[("paypal_list_all_balances","available PayPal balances by currency",{})],
        }
        if text not in plans:
            return Turn([],Final(status="clarification_required",
                                 message="Scripted demo mode supports the sample prompts. Configure OpenAI for free-form chat.",
                                 evidence=[]))
        executed = [output for output in outputs if "tool_ids" not in output]
        if executed and executed[-1]["status"] != "ok":
            return Turn([],Final(status="failed",message="The operation did not complete.",evidence=[]))
        if len(executed) == len(plans[text]):
            payload = executed[-1]["data"]
            if text == DEMO_SALES:
                verified = payload.get("single_page_complete")
                message = "November gross completed sales in UTC: "+", ".join(
                    currency+" "+total for currency,total in sorted(payload["gross_sales_page_totals"].items()))
                if not verified:
                    message = "The available sales result covers only one page."
            elif text == DEMO_DISPUTE:
                verified = True
                message = "Open dispute: "+", ".join(x["dispute_id"] for x in payload["items"]) if payload["items"] else "No matching open dispute."
            else:
                verified = True
                message = json.dumps(payload, ensure_ascii=False)
            return Turn([],Final(status="completed" if verified else "partial",message=message,
                                 evidence=[entry["evidence_id"] for entry in executed]))
        prefix, query, args = plans[text][len(executed)]
        if text==DEMO_DISPUTE and executed:
            args = {**args,"disputed_transaction_id":executed[-1]["data"]["transaction_ids"][0]}
        if text==DEMO_CREATE_SEND and executed:
            args = {"invoice_id":executed[-1]["data"]["id"]}
        match = next((name for name in sorted(names) if name.startswith(prefix[:37]+"_")),None)
        if match:
            return call(match,args,idx)
        if "discover_tools" in names and (not outputs or "tool_ids" not in outputs[-1]):
            return call("discover_tools",{"query":query,"service":prefix.split("_",1)[0]},idx)
        return Turn([],Final(status="failed",message="The required demo operation was outside the shortlist.",evidence=[]))
