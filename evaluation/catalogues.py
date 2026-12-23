"""Nested noisy catalogues using distinct, plausible integration capabilities."""
from itertools import product
from functools import lru_cache

from fastapi import Request

from toolscale.registry import Tool
from toolscale.runtime import base_tools

CORE = [
    "Send invoice","Show invoice details","List invoices","List transactions","List all balances",
    "List disputes","Resolve customer transactions","Refund captured payment","Create draft invoice",
    "Show dispute details"
]
DOMAINS = ["merchant billing","marketplace settlement","subscription collections","expense management",
           "partner fees","vendor procurement","subscription recovery","regional bookkeeping",
           "customer support","shipping claims","gift card sales","platform reconciliation"]
ACTIONS = [
    ("List","read","statement listing with filters and pagination"),
    ("Show","read","retrieve the current state and details for an existing identifier"),
    ("Create","write","create a new draft using currency, recipient and business reference"),
    ("Send","write","deliver a previously created draft to its existing recipient"),
    ("Remind","write","notify the recipient about an outstanding balance"),
    ("Cancel","write","cancel an existing pending action by its reference"),
    ("Reconcile","read","read a provider outcome by original transaction reference"),
    ("Refund","write","return all or part of a previously settled amount"),
    ("Review","read","review the dispute or exception reason and state"),
    ("Disburse","write","transfer an approved batch to its recipients"),
]
ENTITIES = ["invoice","order payment","merchant balance","payout batch","buyer dispute",
            "transaction report","billing credit","refund receipt","reconciliation case"]
CHANNELS = ["storefront","partner portal","test ledger","retail console","seller center","internal operations"]
SIZES=(10,50,100,500,1000,5000)


@lru_cache(maxsize=1)
def synthetic_pool():
    return sorted(synthetic_tools(),key=lambda tool:tool.id)


def synthetic_tools():
    # Different business domains, entities, actions and resource/approval contracts.
    for (verb,effect,description),entity,domain,channel in product(ACTIONS,ENTITIES,DOMAINS,CHANNELS):
        slug="-".join((verb,entity,domain,channel)).lower().replace(" ","-")
        properties={"reference":{"type":"string","maxLength":80},
                    "currency":{"type":"string","pattern":"^[A-Z]{3}$"}}
        required=["reference"]
        if effect=="write":
            properties["body"]={"type":"object","properties":{"amount":{"type":"string"},
                "recipient":{"type":"string"}},"additionalProperties":False}
            if verb in {"Create","Refund","Disburse"}:
                required.append("body")
        yield Tool(service="synthetic",category=domain,title=f"{verb} {entity} for {domain} via {channel}",
                   method="GET" if effect=="read" else "POST",
                   path=f"/synthetic/{slug}/{{reference}}",description=f"{entity.capitalize()} {description}. "
                   f"Applies only to {domain} records originating in the {channel}.",
                   origin="synthetic-fixture",synthetic=True,mock=True,reviewed=True,
                   effect=effect,confirmed=effect=="write",scopes=["evaluation:synthetic"],
                   arguments={"type":"object","properties":properties,"required":required,"additionalProperties":False},
                   response={"type":"object","required":["operation","reference","synthetic"]})


def for_size(size):
    real=[tool for tool in base_tools() if tool.reviewed]
    core=[next(tool for tool in real if tool.title==name) for name in CORE]
    others=[tool for tool in real if tool.id not in {item.id for item in core}]
    # Stable pseudo-random order avoids placing one domain/verb at all small sizes.
    return (core+others+synthetic_pool())[:size]


def mount_synthetic(mock):
    @mock.app.api_route("/synthetic/{operation}/{reference}",methods=["GET","POST"])
    async def synthetic(operation: str,reference: str,request: Request):
        if request.method=="POST":
            mock.state(request).counters["synthetic_write"]+=1
        return {"operation":operation,"reference":reference,"synthetic":True}
