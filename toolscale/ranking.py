"""Mixed retrieval for action-oriented tool descriptions."""
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache

from rank_bm25 import BM25Okapi

from .discovery import Discovery, tokens

STOP = frozenset("a an and are for from how i in is it me my of on or our please the this to using was were what when which with you your".split())
FORMS = {
    "accounts":"account","balances":"balance","buyer":"customer","buyers":"customer",
    "cases":"case","clients":"customer","customers":"customer","details":"detail",
    "dispatch":"send","dispatching":"send","deliver":"send","delivering":"send",
    "delivery":"send","invoicing":"invoice","invoices":"invoice","inv":"invoice",
    "notify":"send","notifications":"send","orders":"order","payments":"payment",
    "payouts":"payout","receipts":"receipt","records":"record","refunds":"refund",
    "sales":"sale","sending":"send","settled":"completed","state":"status",
    "transactions":"transaction","disputes":"dispute","unresolved":"open",
    "active":"open","amounts":"amount","currencies":"currency","funds":"balance",
    "wallet":"balance","volume":"total","revenues":"revenue","users":"user",
    "mapping":"resolve","translate":"resolve","associate":"resolve",
}
READ = frozenset("check get inspect show find list lookup read retrieve review report check verify calculate return view".split())
WRITE = frozenset("send create draft cancel refund remind capture disburse issue transfer delete update accept settle".split())
CLAUSE = re.compile(r"[;\n]+|\b(?:then|followed by)\b|\band (?=(?:check|show|find|list|send|create|confirm|recover|report|look up|verify|return)\b)",re.I)
EXCLUDE = re.compile(r"\b(?:rather than|instead of|not a|ignore)\b[^.;]*",re.I)


@dataclass(frozen=True)
class RankingProfile:
    enriched: bool = True
    reformulate: bool = True
    decompose: bool = True
    metadata: bool = True
    candidates: int = 60
    rerank: int = 20
    rerank_weight: float = 0.06
    adaptive: bool = True


FROZEN_PROFILE = RankingProfile()


def terms(text):
    return [FORMS.get(word, word) for word in tokens(text) if word not in STOP and not word.isdigit()]


def query_views(query, profile):
    cleaned = EXCLUDE.sub("",query).strip() if profile.reformulate else query
    phrases = [part.strip(" ,.") for part in CLAUSE.split(cleaned) if len(terms(part))>=2] if profile.decompose else []
    if len(phrases)<2:
        phrases = []
    normalized = " ".join(terms(cleaned)) if profile.reformulate else cleaned
    return cleaned, [normalized or cleaned] + list(dict.fromkeys(phrases))[:3]


def retrieval_document(tool, enriched):
    if not enriched:
        return tool.document
    fields = (tool.arguments or {}).get("properties",{})
    details = " ".join(fields)
    dependencies = " ".join(tool.dependencies.values())
    return " ".join((tool.title, tool.description, *tool.aliases, tool.service, tool.category,
                     "read only" if tool.effect=="read" else "write action", details, dependencies))


@lru_cache(maxsize=16)
def weighted_index(tools_key):
    return BM25Okapi([list(words) or ["operation"] for words in tools_key])


class RankedDiscovery(Discovery):
    """Retain cross-service candidates, then combine lexical, dense and pairwise relevance."""

    def __init__(self,store,models,profile=FROZEN_PROFILE,shortlist=6):
        super().__init__(store,models,profile.candidates,profile.rerank,shortlist)
        self.profile=profile

    def search(self,query,tools,hybrid=True,*,service=None,category=None,adaptive=True):
        if not hybrid:
            dense = Discovery(self.store,self.models,candidates=30,shortlist=self.shortlist)
            return dense.search(query,tools,False)
        if not tools:
            return [],[]
        profile=self.profile
        self.index(tools)
        cleaned,views=query_views(query,profile)
        dense=self.store.nearest(tools,self.models.identity,self.models.encode([cleaned])[0],profile.candidates)
        by_id={tool.id:tool for tool in tools}
        doc_tokens=tuple(tuple(terms(retrieval_document(tool,profile.enriched))) for tool in tools)
        index=weighted_index(doc_tokens)
        stages={}
        signals={}
        primary=terms(views[0])
        first=primary[0] if primary else ""
        read_intent=first in READ or bool({"status","detail","breakdown","total"} & set(primary)) and first not in WRITE
        for number,view in enumerate(views):
            words=set(terms(view))
            if not words:
                continue
            lexical=index.get_scores(list(words))
            pool=[]
            group=defaultdict(list)
            for tool,raw in zip(tools,lexical,strict=True):
                title=set(terms(tool.title))
                aliases=set(terms(" ".join(tool.aliases))) if profile.enriched else set()
                match=0.8*len(words&title)+0.35*len(words&aliases)
                if profile.metadata:
                    labels=set(terms(tool.category))
                    service_names=set(tokens(tool.service))
                    if service_names & set(tokens(view)):
                        match+=4.0
                    if service and service.casefold()==tool.service.casefold():
                        match+=2.5
                    if category and set(terms(category)) & labels:
                        match+=1.5
                    match+=0.5*len(words&labels)
                    if read_intent and tool.effect=="write":
                        match-=2.5
                    if first in WRITE and tool.effect=="write" and first in title:
                        match+=2.0
                value=float(raw)*0.45+match
                row=(tool.id,value)
                pool.append(row)
                group[tool.service].append(row)
                signals[tool.id]=max(signals.get(tool.id,float("-inf")),value)
            key=lambda pair:(-pair[1],pair[0])
            ordered=sorted(pool,key=key)
            stages[f"bm25_{number}"]=ordered[:profile.candidates]
            if profile.metadata:
                for provider,items in group.items():
                    stages[f"service_{number}_{provider}"]=sorted(items,key=key)[:4]
        stages["semantic"]=[(entry["id"],entry["score"]) for entry in dense]
        rows={}
        for name,values in stages.items():
            for rank,(identifier,value) in enumerate(values,1):
                row=rows.setdefault(identifier,{"id":identifier,"rrf":0.0})
                if name=="semantic":
                    row["semantic"]=value
                    row["semantic_rank"]=rank
                elif name=="bm25_0":
                    row["bm25"]=value
                    row["bm25_rank"]=rank
                else:
                    row.setdefault("additional_lanes",[]).append(name)
                if not name.startswith("service_"):
                    row["rrf"]+=(1.0 if name.startswith("bm25") else 0.55)/(20+rank)
        maximum=max((signals.get(identifier,0) for identifier in rows),default=1)
        scale=max(1,maximum)
        for identifier,row in rows.items():
            row["lexical_signal"]=signals.get(identifier,0)
            row["score"]=row["lexical_signal"]/scale+row["rrf"]*3
        fused=sorted(rows.values(),key=lambda row:(-row["score"],row["id"]))
        for rank,row in enumerate(fused,1):
            row["fused_rank"]=rank
        if profile.rerank:
            depth=min(len(fused),profile.rerank)
            head=fused[:depth]
            scores=self.models.rank(cleaned,[retrieval_document(by_id[row["id"]],profile.enriched) for row in head])
            if scores is not None:
                cross_order=sorted(range(depth),key=lambda i:(-float(scores[i]),head[i]["id"]))
                cross_rank={head[index]["id"]:rank for rank,index in enumerate(cross_order)}
                for row,relevance in zip(head,scores,strict=True):
                    row["rerank"]=float(relevance)
                    row["score"]+=profile.rerank_weight*(1-cross_rank[row["id"]]/max(1,depth-1))
                fused=sorted(fused,key=lambda row:(-row["score"],row["id"]))
            else:
                for row in head:
                    row["rerank_status"]="non_finite_model_scores"
        if profile.metadata:
            # Penalize adjacent near-duplicates within a service/category, using only metadata.
            ranked=[]
            groups=Counter()
            remaining=list(fused)
            while remaining and len(ranked)<20:
                def priority(row):
                    tool=by_id[row["id"]]
                    penalty=groups[tool.service,tool.category.casefold()]*0.11
                    return row["score"]-penalty
                best=max(remaining,key=priority)
                ranked.append(best)
                remaining.remove(best)
                tool=by_id[best["id"]]
                groups[tool.service,tool.category.casefold()]+=1
            fused=ranked+remaining
        size=self.shortlist
        if profile.adaptive and adaptive and size<10 and len(fused)>size:
            close=fused[min(size,len(fused)-1)]["score"]>=fused[0]["score"]*0.77
            if len(views)>1 or close:
                size=min(10,size+4)
        return [row["id"] for row in fused[:size]],fused
