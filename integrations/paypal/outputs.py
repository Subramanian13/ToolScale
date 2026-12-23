"""PayPal-specific response interpretation for the reporting integration."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation


def sales_page(data):
    totals = defaultdict(Decimal)
    seen = set()
    for record in data.get("transaction_details", []):
        tx = record.get("transaction_info", {})
        identity = (tx.get("transaction_id"), tx.get("transaction_event_code"),
                    tx.get("transaction_initiation_date"))
        if identity in seen or tx.get("transaction_status") != "S" or tx.get("transaction_event_code") != "T0006":
            continue
        seen.add(identity)
        amount = tx.get("transaction_amount", {})
        try:
            totals[amount["currency_code"]] += Decimal(amount["value"])
        except (KeyError, InvalidOperation, TypeError):
            continue
    return {**data, "gross_sales_page_totals":{currency:str(value) for currency,value in totals.items()},
            "sales_definition":"Completed T0006 payments before refunds and fees",
            "single_page_complete":data.get("total_pages",0) <= 1}
