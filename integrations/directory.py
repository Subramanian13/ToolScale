"""Second service demonstrates custom tool registration and typed lookup."""
from fastapi import HTTPException

from toolscale.registry import Tool


def catalogue():
    return [Tool(service="directory", category="customer identity", title="Resolve customer transactions",
                 method="GET", path="/directory/customers/{customer_id}/transactions",
                 description="Look up an internal customer ID, such as user_123, to obtain their merchant transaction IDs for a dispute search.",
                 aliases=["customer identity crosswalk", "map application user ID to payments",
                          "lookup merchant transaction references for internal customer"],
                 arguments={"type":"object","properties":{"customer_id":{"type":"string","pattern":"^user_[0-9]+$"}},
                            "required":["customer_id"],"additionalProperties":False},
                 response={"type":"object","required":["customer_id","transaction_ids"]},
                 effect="read", scopes=["customer_identity:read"], reviewed=True, mock=True)]


def mount(mock):
    @mock.app.get("/directory/customers/{customer_id}/transactions")
    def customer_transactions(customer_id: str):
        if customer_id != "user_123":
            raise HTTPException(404)
        return {"customer_id":customer_id,"transaction_ids":["TX-1"]}
