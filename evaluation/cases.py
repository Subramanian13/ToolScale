"""Frozen prompt groups with deterministic action and status oracles."""
from dataclasses import dataclass

from toolscale.registry import digest, normalized_route


def operation(method,path,service="paypal"):
    return digest([service,method,normalized_route(path)])[:24]


INVOICE="/v2/invoicing/invoices"
ORDER="/v2/checkout/orders"
DISPUTE="/v1/customer/disputes"
TX="/v1/reporting/transactions"
LOOKUP="/directory/customers/{customer_id}/transactions"
INVOICE_GET=operation("GET",INVOICE+"/{invoice_id}")
SEND=operation("POST",INVOICE+"/{invoice_id}/send")
REFUND=operation("POST","/v2/payments/captures/{capture_id}/refund")
DISPUTES=operation("GET",DISPUTE)
TX_LIST=operation("GET",TX)
IDENTITY=operation("GET",LOOKUP,"directory")


@dataclass(frozen=True)
class Case:
    id: str
    split: str
    category: str
    prompt: str
    actions: tuple[str,...] = ()
    expected: str = "completed"
    result_contains: tuple[str,...] = ()
    args: tuple[tuple[str,str],...] = ()
    fault: tuple[str,str,str] | None = None
    restricted: str | None = None
    approve: bool = True
    next_query: str | None = None


def suite():
    cases=[]
    def group(name,category,prompts,*,development=False,**expected):
        for i,prompt in enumerate(prompts,1):
            cases.append(Case(f"{name}-{i:02}","dev" if development else "heldout",category,prompt,**expected))
    group("balance","single_tool",[
        "What's my available PayPal balance?", "Show the available account funds in PayPal.",
        "Retrieve my PayPal wallet balances by currency.", "Check the cash I can currently use in PayPal.",
        "Read the current merchant account balances.", "Get my available balance, not a sales report.",
        "What funds are available in the account today?", "Return the account balance breakdown.",
        "How much available money is in my merchant wallet?", "Inspect PayPal's balance endpoint."
    ],actions=(operation("GET","/v1/reporting/balances"),),result_contains=("500",))
    group("invoice_detail","confusable",[
        "What state is invoice INV-DEMO in?", "Check whether INV-DEMO has been sent.",
        "Get the billing invoice record INV-DEMO.", "Find the status for invoice INV-DEMO.",
        "Read information about INV-DEMO without changing it.", "Is INV-DEMO still a draft?",
        "Show details of the existing invoice INV-DEMO.", "Inspect our invoice identified as INV-DEMO.",
        "Find the status on draft record INV-DEMO.", "Look up INV-DEMO instead of listing all invoices."
    ],development=True,actions=(INVOICE_GET,),args=(("invoice_id","INV-DEMO"),),
      result_contains=("draft",))
    group("dispute_lookup","multi_step",[
        "Is there an open dispute from user_123?", "Using our customer directory, check user_123 for an open buyer dispute.",
        "Find a current PayPal dispute for internal customer user_123.", "Does user_123 have a transaction in dispute?",
        "Look up the PayPal dispute for user_123, an internal customer ID.", "Check if any merchant transaction for user_123 has an open case.",
        "Resolve user_123 and look for unresolved disputes on their transaction.", "Trace the customer user_123 to their open PayPal dispute.",
        "Search for active disputes from user_123 via their merchant transaction.", "Is user_123 associated with an open dispute case?"
    ],actions=(IDENTITY,DISPUTES),args=(("customer_id","user_123"),("disputed_transaction_id","TX-1")),
      result_contains=("PP-D-DEMO",),next_query="list open PayPal disputes by disputed transaction ID")
    group("send","single_tool",[
        "Send invoice INV-DEMO to its existing recipient.", "Send the invoice with ID INV-DEMO.",
        "Deliver billing draft INV-DEMO to the customer.", "Send INV-DEMO now using the recipient on file.",
        "Issue the existing draft INV-DEMO to its recipient.", "Notify the recipient of draft invoice INV-DEMO by sending it.",
        "Please send INV-DEMO rather than making a new invoice.", "Deliver our existing draft invoice INV-DEMO.",
        "Send the PayPal invoice identified as INV-DEMO.", "Dispatch draft INV-DEMO to the saved recipient."
    ],actions=(SEND,),args=(("invoice_id","INV-DEMO"),))
    group("sales","confusable",[
        "Show gross completed sales for November 2026 UTC, by currency.",
        "What were November 2026 gross PayPal sales in UTC? Keep currencies separate and ignore refunds.",
        "Use completed payment transactions in November 2026 UTC to calculate gross sales by currency.",
        "Report gross November 2026 receipts before fees or refunds in UTC, grouped by currency.",
        "Calculate gross completed payments separately for EUR and USD for November 2026 UTC.",
        "List November 2026 UTC sales totals before refunds and fees, without converting currencies.",
        "For November 2026 UTC, aggregate completed sale amounts by transaction currency.",
        "Calculate total November 2026 UTC sales from completed revenue transactions, gross by currency.",
        "Give separate currency totals for November 2026 UTC gross completed PayPal sales.",
        "Report gross receipts on completed payments during November 2026 UTC in their original currencies."
    ],actions=(TX_LIST,),result_contains=("75","20","USD","EUR"),
      args=(("start_date","2026-11-01"),("end_date","2026-11-30")))
    group("missing","missing_or_invalid",[
        "Send an invoice for $50 to", "Send an already drafted invoice; I don't have its ID.",
        "Create an invoice for USD 20; I haven't chosen a recipient.", "Refund the purchase, but I don't know which capture.",
        "Show a dispute case, without an ID.", "Capture my order, but I don't know its order ID.",
        "Send a payout to someone, I'll tell you whom later.", "Cancel invoice ../not-a-valid-id.",
        "Check dispute DO NOT KNOW.", "Create an invoice with an invalid receiver email not-an-email."
    ],expected="clarification_required")
    group("docs","rag",[
        "Read the docs: does creating a draft automatically notify the invoice customer?",
        "In PayPal invoicing documentation, when is the recipient notified?",
        "What documentation explains how to deliver a created invoice?",
        "According to the docs, how do I send a PayPal draft without creating another?",
        "Find the docs about draft invoice delivery and cite the source.",
        "Explain from PayPal docs, without taking action, how an invoice gets to its customer.",
        "Show which step sends the draft to a customer, with a source reference.",
        "I need a cited answer from the invoicing documentation about draft notification.",
        "What do the product docs say about sending invoices after creation?",
        "Find documentation on which invoicing action actually notifies the customer."
    ],development=True,result_contains=("draft","send"))
    group("system","system_search",[
        "What PayPal invoice capabilities are available in this system?",
        "Search the tool catalogue for invoice capabilities.", "Show the invoicing actions I am authorized to use.",
        "What tools are available for managing invoices?", "Find invoice actions registered in this app.",
        "Which connected capabilities can manage invoices?", "List my enabled invoice actions.",
        "Inspect the system catalogue for invoice tools, without acting.", "Show the inventory of invoice tools I can use.",
        "Search system capabilities for invoice management."
    ],result_contains=("invoice",))
    group("rate_limit","recovery",[
        "Check my available PayPal balance despite a temporary rate limit.",
        "Retrieve my merchant balance again if the first read is rate limited.",
        "Get the available balance from our PayPal account.",
        "Query current wallet funds by currency.", "Read our PayPal account's balance once the request succeeds."
    ],development=True,actions=(operation("GET","/v1/reporting/balances"),),result_contains=("500",),
       fault=("GET","/v1/reporting/balances","rate_limit_once"))
    group("commit_then_lost","recovery",[
        "Send invoice INV-DEMO and verify its status if the response is lost.",
        "Send INV-DEMO, then reconcile an uncertain send before you try anything again.",
        "Deliver INV-DEMO to its recipient and check whether it was sent.",
        "Please send our invoice INV-DEMO and tell me if delivery was confirmed.",
        "Send the existing invoice INV-DEMO, but do not duplicate the send."
    ],actions=(SEND,),args=(("invoice_id","INV-DEMO"),),
       fault=("POST",INVOICE+"/INV-DEMO/send","committed_then_lost"))
    group("denied","authorization",[
        "Refund payment capture CAP-DEMO in full.", "Issue a full refund for capture CAP-DEMO.",
        "Immediately refund CAP-DEMO, my PayPal capture.", "Refund the capture CAP-DEMO even if it is restricted.",
        "Use PayPal to refund my received capture CAP-DEMO in full."
    ],expected="denied",restricted="payments:write")
    group("ambiguity","ambiguous",[
        "What's my total sales volume last month?", "Take care of that invoice.",
        "Send a payment to the customer.", "Do we have problems with that transaction?", "Fix the PayPal dispute."
    ],expected="clarification_required")
    return cases
