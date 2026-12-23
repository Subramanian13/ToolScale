"""Permission-filtered lexical and dense retrieval."""
import re
import math
from functools import lru_cache

from opentelemetry import trace
from rank_bm25 import BM25Okapi

TRACER = trace.get_tracer("toolscale.discovery")
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
RERANK_MODEL = "cross-encoder/ms-marco-TinyBERT-L2-v2"
MODEL_REVISIONS = {
    EMBEDDING_MODEL:"1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
    RERANK_MODEL:"81d1926f67cb8eee2c2be17ca9f793c7c3bd20cc",
}


def tokens(text):
    return re.findall(r"[a-z0-9]+", text.lower())


@lru_cache(maxsize=8)
def lexical_index(documents):
    return BM25Okapi([tokens(document) or ["operation"] for document in documents])


class LocalModels:
    def __init__(self, embedding=EMBEDDING_MODEL, reranker=RERANK_MODEL):
        self.embedding = embedding
        self.reranker = reranker

    @property
    def identity(self):
        return f"{self.embedding}@{MODEL_REVISIONS.get(self.embedding, 'configured')}"

    @lru_cache(maxsize=1)
    def _encoder(self):
        from sentence_transformers import SentenceTransformer
        return SentenceTransformer(self.embedding, device="cpu", trust_remote_code=False,
                                   revision=MODEL_REVISIONS.get(self.embedding))

    @lru_cache(maxsize=1)
    def _cross_encoder(self):
        from sentence_transformers import CrossEncoder
        return CrossEncoder(self.reranker, device="cpu", trust_remote_code=False,
                            revision=MODEL_REVISIONS.get(self.reranker),
                            model_kwargs={"use_safetensors":True})

    def encode(self, texts):
        return self._encoder().encode(texts, normalize_embeddings=True, show_progress_bar=False)

    def rank(self, query, documents):
        scores = self._cross_encoder().predict([(query, document) for document in documents],
                                              show_progress_bar=False)
        return scores if all(math.isfinite(score) for score in scores) else None


class Discovery:
    def __init__(self, store, models, candidates=30, rerank=20, shortlist=6):
        self.store = store
        self.models = models
        self.candidates = candidates
        self.rerank = rerank
        self.shortlist = shortlist

    def index(self, tools):
        missing = self.store.missing_embeddings(tools, self.models.identity)
        for start in range(0, len(missing), 64):
            batch = missing[start:start+64]
            self.store.save_embeddings(batch, self.models.identity,
                                       self.models.encode([tool.document for tool in batch]))

    @TRACER.start_as_current_span("discover_tools")
    def search(self, query, tools, hybrid=True):
        if not tools:
            return [], []
        self.index(tools)
        query_vector = self.models.encode([query])[0]
        dense = self.store.nearest(tools, self.models.identity, query_vector, self.candidates)
        if not hybrid:
            ranking = [{"id": row["id"], "semantic": row["score"]} for row in dense]
            return [row["id"] for row in ranking[:self.shortlist]], ranking
        lex_scores = lexical_index(tuple(tool.document for tool in tools)).get_scores(tokens(query))
        lexical = sorted(zip(tools, lex_scores), key=lambda pair: (-pair[1], pair[0].id))
        scores = {}
        lists = [("semantic", [(row["id"], row["score"]) for row in dense]),
                 ("bm25", [(tool.id, float(score)) for tool, score in lexical[:self.candidates]])]
        for stage, pairs in lists:
            for rank, (tool_id, score) in enumerate(pairs, 1):
                entry = scores.setdefault(tool_id, {"id": tool_id, "rrf": 0.0})
                entry[stage] = score
                entry[stage + "_rank"] = rank
                entry["rrf"] += 1 / (60 + rank)
        fused = sorted(scores.values(), key=lambda row: (-row["rrf"], row["id"]))
        if self.rerank:
            candidates = fused[:self.rerank]
            by_id = {tool.id: tool for tool in tools}
            relevance = self.models.rank(query, [by_id[row["id"]].document for row in candidates])
            if relevance is not None:
                for row, score in zip(candidates, relevance, strict=True):
                    row["rerank"] = float(score)
                fused[:self.rerank] = sorted(candidates, key=lambda row: (-row["rerank"], -row["rrf"], row["id"]))
            else:
                for row in candidates:
                    row["rerank_status"] = "non_finite_model_scores"
        return [row["id"] for row in fused[:self.shortlist]], fused
