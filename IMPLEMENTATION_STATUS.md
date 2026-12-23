# ToolScale implementation status

## Delivered

| Phase | Result |
| --- | --- |
| 2. Registry | PostgreSQL-backed versioned registry with OpenAPI, Postman and custom import paths, separate review flags and incremental publication. PayPal's pinned snapshot contains 116 request leaves, 114 unique operations and 2 duplicate request entries. Direct Postman JSON export returned HTTP 403 in this environment. |
| 3. Discovery | True BM25, exact pgvector cosine search, reciprocal rank fusion and a local cross-encoder. Retrieval runs over eligible tool versions. Dynamic discovery replaces the active model schema shortlist on subsequent turns. |
| 4. Harness | Bounded native Responses adapter, structured outcomes, checkpointed call state, confirmation and clarification handlers. A labelled scripted reviewer driver exercises the same registry, discovery and executor without an OpenAI key. |
| 5. Execution | HTTPX mock transport, optional PayPal Sandbox OAuth read integration, tenant/principal checks, wire validation, configured routes, durable dispatch intent, confirmation fingerprints, bounded read retries and lookup-based recovery. Ambiguous writes are reconciled or put in review. |
| 6. Knowledge and system search | Separate Postgres chunk store, embedding retrieval and reranking with source references. Typed system queries cover visible capabilities, integrations, tenant and actor-scoped history, and sanitized logs. |
| 7. Observability | Persistent sanitized event timeline with exposure, retrieval scores, timings, selections, transport status, retries and provider token usage where available. OpenTelemetry spans and optional console exporter. |
| 8. Evaluation | A–D execution runner, 100 cases in independent development and held-out groups, six nested catalogue sizes, and an authenticated native Responses preflight command. Completed baseline and frozen retrieval comparisons and attempted the native matrix. The resumed run scored the previously blocked cells within the user-approved budget. |
| 9. Frontend | React and TypeScript frontend with chat, confirmation, candidate scores, schema exposure and execution timeline, inventory browser and data-backed evaluation dashboard. |
| 10. Reviewer documentation | Setup and API instructions, demo prompts, evaluation reproduction and known deployment limits. PDF finalization and repository publication are reserved for the submission step. |

## Inventory and validation

- **Inventory:** 114 imported PayPal operations. 17 are reviewed, executable and mock-supported under the reviewer grant, and 97 remain inventory-only. Directory adds one reviewed mock operation. The benchmark uses at most 18 reviewed real/custom definitions and up to 4,982 labelled synthetic distractors.
- **Source:** Postman collection ID `92a85d0e-51e7-47da-9f83-c45dcb1cdf24`. Official PayPal backup commit `f0f3f860c0281c978d8d9c1bccf97c56b88daa88`, SHA-256 `e3fcfc9de2408a6de51e28660c8db6f24efb3f0b061879fc03e5b729d05d5a51`. The pinned raw file matched the downloaded source used for the inventory, and the operator CLI reproduced the count. The operation count describes that exact version of the collection.
- **Automated tests:** 16 passed with PostgreSQL and pgvector. Coverage includes direct and model-proposed unauthorized operations, same-tenant wrong-actor and cross-tenant access, unexposed-schema dispatch, invalid arguments, forged or mismatched confirmations, duplicate dispatch, ambiguous write outcomes, execution budgets, reopened checkpoints, ingestion and schema references.
- **Scripted reviewer demos:** The six scripted demos passed in the previous implementation pass. They used local retrieval, PostgreSQL and mock HTTP. Those results are independent of the actual native agent measurements.
- **Actual native demos:** All six passed with GPT-5.4 mini and mock APIs. Separate system-search, ambiguous-write recovery and native rediscovery probes also passed. The draft-and-send flow approved two distinct writes and sent the returned draft ID. The dispute run resolved a Directory customer to a PayPal transaction and observed changing exposed schemas. [Native results](artifacts/llm-demos-final/native_demos.csv)
- **Authenticated preflight:** 12, 52, 102, 502 and 1,002 submitted function definitions accepted. The 5,002-definition direct-call payload was rejected with HTTP 400 and `context_length_exceeded`. [Preflight](artifacts/llm-preflight/preflight.csv)

## Retrieval quality

- The [failure analysis](RETRIEVAL_QUALITY.md) documents misses at every size and gives actual operation-level examples. At 5,000, nine old hybrid misses occurred before reranking, three were outside the rerank window, four were demoted out of the first six by the cross-encoder, and one remained below six.
- The new retrieval stack uses reviewed operation vocabulary, normalized and decomposed queries, non-restrictive service/category hints, cross-service candidate lanes, diversity-aware ranking and a lightly weighted cross-encoder. C uses a fixed six-tool shortlist; D can expand to ten and rediscover up to three times. The selected profile was frozen after development.
- On the 26 fresh tests at 5,000 tools, Recall@3/6/10/20 was **86.5% / 90.4% / 92.3% / 94.2%**. Adaptive coverage was **92.3%**. Retrieval P95 was **307 ms** and serialized API definition size averaged **787 tokens at six**, **920 tokens adaptively**. Historical held-out Recall@6 rose from **66.7% to 97.8%** at 5,000. These are retrieval-only outcomes. [Fresh results](artifacts/retrieval-fresh/summary.csv)
- The native development smoke run measured eight trials and approximately **USD 0.02047** in model usage. It preceded the final tuning and was used to size the full run. [Smoke results](artifacts/llm-smoke-baseline/strategy_summary.csv)

## Remaining verification and architectural deviations

- The authenticated recheck succeeded. The resume scored 179 of 179 pending trials and preserved the 1,546 prior scores. The consolidated matrix has **1,725/1,725 supported trials scored (100.0%)**, with **$2.01** in incremental measured API usage, including the availability probe. The 5,000-tool direct arm remains unsupported for the tested schema payload. [Consolidated benchmark](artifacts/llm-benchmark-consolidated/strategy_summary.csv) · [Submission audit](SUBMISSION_READINESS.md)
- The first cross-encoder checkpoint produced non-finite scores on this Mac's CPU. Replaced it with the smaller MS MARCO TinyBERT checkpoint, pinned alongside the MiniLM embedding model. The implementation records invalid reranker scores and uses the available fused ranking in that case.
- The mock provider uses HTTPX ASGI transport inside the backend process. Mock resource state resets when the backend restarts. PostgreSQL retains the agent ledger, approvals, tool versions and audit events.
- The local reviewer HTTP credential maps to one server-selected tenant. Integration scopes and actor-scoped storage access are enforced in application code. Production identity, database row-level security, secret vault integration, retention/at-rest protection and background workers remain deployment work.
- 97 PayPal operations need operation-specific schema and fixture enrichment before execution. Sandbox credentials, entitlements, OAuth and response variants have not been exercised against PayPal Sandbox.
- Provider paging arguments and metadata are exposed. Gross sales use deterministic per-page decimal totals for the documented mock case. Multi-page sales aggregation, long date-window slicing and a complete transaction event-code mapping are pending.
- Status lookups are registered for selected ambiguous writes. Workflows without a verified reconciliation method remain in review. Idempotency keys are persisted with the attempt where supported. Automatic replay of uncertain writes is disabled.
- Langfuse is optional integration work. Local OpenTelemetry spans, database events and the UI timeline are available without an external observability service.


## Final submission verification

The accepted application features and evaluation data are frozen. The reviewer lockfile upgrades the local inference stack. The archived benchmark lock is available for historical reproduction. The updated Python lockfile audit reported zero known findings. The quick-start and six scripted mock demos passed under the updated stack, alongside 16 PostgreSQL-backed tests, the frontend build, and Compose and shell validation. No paid model requests were issued during final preparation. [Dependency assessment](DEPENDENCY_AUDIT.md) · [Review packet](SUBMISSION_READINESS.md) · [Solution PDF](output/pdf/ToolScale-Solution.pdf)
