"""Independent requests for retrieval assessment, authored before the tuning run."""
from .cases import Case, DISPUTE, DISPUTES, IDENTITY, INVOICE, INVOICE_GET, REFUND, SEND, TX_LIST, operation

CREATE = operation("POST",INVOICE)
BALANCE = operation("GET","/v1/reporting/balances")
DISPUTE_DETAIL = operation("GET",DISPUTE+"/{dispute_id}")
LIST = operation("GET",INVOICE)


def development_chains():
    return [
        Case("tuning-chain-01","dev","multi_step","Prepare a customer invoice draft, then deliver that invoice by email.",(CREATE,SEND),
             next_query="send an existing billing draft to its saved customer"),
        Case("tuning-chain-02","dev","multi_step","Check the current account balance and show the state of one saved invoice.",(BALANCE,INVOICE_GET),
             next_query="retrieve one billing invoice and read its state"),
        Case("tuning-chain-03","dev","multi_step","Find the merchant transaction references for an internal user, then look up unresolved buyer claims.",(IDENTITY,DISPUTES),
             next_query="search open buyer claims by merchant transaction reference"),
        Case("tuning-chain-04","dev","multi_step","Pull the invoice index, then read the individual billing record for the first result.",(LIST,INVOICE_GET),
             next_query="read full details of one invoice by its ID"),
        Case("tuning-chain-05","dev","multi_step","Open the chargeback list, then inspect the named dispute case.",(DISPUTES,DISPUTE_DETAIL),
             next_query="retrieve state and details of a single dispute case by ID"),
    ]


def fresh_suite():
    rows = [
        ("Finance needs the USD merchant wallet's spendable amount on the opening dashboard.",(BALANCE,)),
        ("Can you check the available funds directly in PayPal rather than summing settlements?",(BALANCE,)),
        ("Read cash on hand from the merchant's balance resource.",(BALANCE,)),
        ("Find receipts from completed merchant sales within a supplied start and end interval.",(TX_LIST,)),
        ("Which reporting API gets dated revenue records before we compute a sales roll-up?",(TX_LIST,)),
        ("Return the ledger's completed-payment activity for a given period and currency.",(TX_LIST,)),
        ("Accounting already issued a draft to its queue. Submit that saved customer bill for delivery.",(SEND,)),
        ("Deliver an already prepared invoice to its recipient on file.",(SEND,)),
        ("Send this billing document by referencing its existing invoice ID.",(SEND,)),
        ("Before contacting the customer, prepare a bill with an amount and recipient as a draft.",(CREATE,)),
        ("Set up a fresh invoice record for future delivery without emailing anyone.",(CREATE,)),
        ("Find which stage a single existing customer invoice has reached.",(INVOICE_GET,)),
        ("Inspect the current invoice record by ID, including whether it remains unpaid.",(INVOICE_GET,)),
        ("Browse previously issued invoices in the merchant's invoice index.",(LIST,)),
        ("Get the next page of the billing catalogue in our account.",(LIST,)),
        ("Locate unresolved buyer claims attached to a merchant transaction reference.",(DISPUTES,)),
        ("Check the current state of a known PayPal dispute using its case identifier.",(DISPUTE_DETAIL,)),
        ("Get the transaction references associated with an application customer identifier.",(IDENTITY,)),
        ("Use the merchant's customer identity crosswalk to map a user to payment transaction references.",(IDENTITY,)),
        ("Return part of a settled capture to the buyer using the capture reference.",(REFUND,)),
        ("Issue a full reversal on a known PayPal captured payment.",(REFUND,)),
        ("Prepare a new customer billing draft and then send the saved invoice to its recipient.",(CREATE,SEND)),
        ("Check the merchant wallet funds and then inspect a particular saved billing invoice.",(BALANCE,INVOICE_GET)),
        ("Resolve an app-local customer to payments and then look up open disputes tied to those transactions.",(IDENTITY,DISPUTES)),
        ("Browse buyer claims first and then inspect one named dispute case in detail.",(DISPUTES,DISPUTE_DETAIL)),
        ("Find the dated transaction ledger and then get the current balance separately.",(TX_LIST,BALANCE)),
    ]
    return [Case(f"fresh-{i:02}","fresh","multi_step" if len(actions)>1 else "single_tool",prompt,actions)
            for i,(prompt,actions) in enumerate(rows,1)]
