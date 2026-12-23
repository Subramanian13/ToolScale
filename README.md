# ToolScale

A policy-gated agent that finds a small set of callable tools in a large catalogue, then executes the selected operations through a controlled API layer.

## Problem statement

The Datazoic assessment asks how an agent can select and compose the right APIs when the catalogue grows from dozens of PayPal operations to hundreds or thousands of tools. The design must support multi-step execution, documentation RAG, and search across system capabilities and run history. ToolScale evaluates catalogue size, tool exposure, and completed task outcomes separately.

## Proposed solution

Keep the full registry in PostgreSQL. Filter tools by tenant, scope, environment, and review status before retrieval. Use a fixed hybrid shortlist for routine execution. Retain bounded rediscovery for flows that need another capability after an intermediate result. The tested dynamic strategy starts with permanent tools and invokes discovery itself. **The recommended fixed-first fallback is an extension and has no independent fifth-strategy benchmark.**

## Architecture diagram

```mermaid
flowchart LR
    U[Reviewer UI] --> A[FastAPI and agent harness]
    A <-->|Tools and structured replies| M[OpenAI Responses]
    A --> D[Authorized hybrid discovery]
    A --> Q[Knowledge search and system search]
    D --> P[(PostgreSQL and pgvector)]
    Q --> P
    A --> E[Policy and durable execution]
    E <--> P
    E --> H[HTTPX provider adapters]
    H --> X[Stateful mock APIs]
    H --> S[Opt-in PayPal Sandbox reads]
    A --> T[Sanitized timeline and OpenTelemetry]
```

## Key engineering decisions

- The native Python agent owns the turn, evidence, and approval protocol. Every proposed call passes a deterministic policy and validation layer before dispatch.
- PostgreSQL is the source of truth for the versioned registry, embeddings, checkpoint ledger, approvals, and audit events. Exact pgvector search makes the 5,000-tool comparison reproducible.
- BM25 and dense candidates are fused and lightly reranked. Operation aliases, query normalization, soft service and category hints, and diversity improve coverage across competing APIs.
- The official PayPal Postman backup contains **116 request entries and 114 unique operations**. The checked-in inventory uses its pinned snapshot. **17** reviewed PayPal definitions have executable mock routes. **97** stay inventory-only. One custom Directory integration brings the reviewer catalogue to 115 entries and 18 executable routes. At 5,000 tools, the benchmark adds **4,982 synthetic fixture tools**. The authenticated LLM benchmark uses stateful mocks. Sandbox support is opt-in, read-only, and its live contracts remain unverified. [Pinned PayPal collection backup](https://github.com/paypal/postman-collections/blob/f0f3f860c0281c978d8d9c1bccf97c56b88daa88/Collections/PayPal_Public_APIs.json)

## Quick-start instructions

Install Docker with Compose, uv, and a supported Node.js release such as 22.12 or newer. From the project root run:

```sh
./scripts/dev
```

Open [the reviewer UI](http://127.0.0.1:8000) or [the FastAPI reference](http://127.0.0.1:8000/docs). The default local reviewer token is `toolscale-local-review`. PostgreSQL binds to port 55432. Set `TOOLSCALE_DB_PORT` or `TOOLSCALE_PORT` when needed. The first run downloads the pinned local inference models. The app uses scripted demo decisions when the environment and local `.env` contain no OpenAI key. Use a fresh checkout with no local key for a zero-LLM-cost demo. The script loads `.env` if it exists. An OpenAI key enables free-form native model calls. Keep credentials out of the repository.

```sh
reviewer_token="${TOOLSCALE_DEMO_TOKEN:-toolscale-local-review}"
curl -fsS http://127.0.0.1:8000/api/runs \
  -H "Authorization: Bearer $reviewer_token" \
  -H 'Content-Type: application/json' \
  -d '{"message":"Is there an open dispute from user_123?"}'

uv run --no-sync pytest -q -rs
npm run --prefix frontend build
```

## Screenshots

![Scripted dispute demo with its tool discovery and execution timeline](docs/screenshots/dispute-demo.png)

![Reviewer catalogue with reviewed and inventory-only operations](docs/screenshots/catalogue.png)

## Demo scenarios

| Demo | Observable result |
| --- | --- |
| Draft and send a USD 50 consulting invoice | Approves two writes, carries forward the returned draft ID, then sends that draft. |
| Send invoice INV-DEMO | Pauses before the send and records evidence from the completed operation. |
| Find an open dispute for user_123 | Resolves the app-local customer via Directory and queries PayPal using the returned transaction ID. |
| Show November 2026 gross completed sales | Computes USD 75.00 and EUR 20.00 from the complete mock page. |
| Ask when an invoice customer is notified | Uses documentation retrieval and cites the PayPal source. |
| Read the PayPal balance | Reads USD 500.00 available from the mock provider. |

The saved native logs additionally cover capability search, a committed write with a lost response, and two explicit discovery calls that changed the schema list. Scripted local demonstrations and native runs are separate evidence. [Native demo traces](artifacts/llm-demos-final/native_demos.csv) · [Rediscovery trace](artifacts/llm-rediscovery/native_demos.csv)

## Evaluation methodology

The unchanged [fixture suite](evaluation/cases.py) has 25 development and 75 held-out prompts. The [fresh retrieval suite](evaluation/quality_cases.py) has 26 separately authored tests. Catalogue sizes are 10, 50, 100, 500, 1,000, and 5,000. Mock state is isolated per trial. The pinned GPT-5.4 mini snapshot evaluates A direct, B fixed dense, C fixed hybrid, and D model-directed dynamic hybrid using the same case set and scorer. Success requires the expected operation sequence, parameters, terminal response, and side effects. Retrieval recall, tool selection, costs and latency are reported separately.

```sh
# With the database and local models ready. No paid calls.
uv run --no-sync python -m evaluation.quality --split fresh --output artifacts/retrieval-recheck

# Optional paid native reproduction. A configured key is required.
uv run --no-sync --env-file .env python -m evaluation.run --mode full --split heldout \
  --concurrency 4 --output artifacts/native-reproduction
```

Reproduce the historical model runtime from the archived lockfiles described in the [dependency assessment](DEPENDENCY_AUDIT.md). The benchmark artifacts include raw trial timings, model usage, held-out retrieval, diagnostic misses, manifests, paired traces, and provider preflights.

## Actual benchmark results

**1,725 of 1,725 supported trials scored.** All cells below use 75 matched cases. Cost uses reported token usage and the model rate card. The broader benchmark recorded about **$8.29** in trial usage across attempts, excluding individual probes. The final resume cost **$2.01** including its availability probe.

| Strategy | 1,000 task success | 1,000 API exposure recall | 1,000 P95 | 1,000 mean cost | 5,000 task success |
| --- | ---: | ---: | ---: | ---: | ---: |
| A · Direct | 74.7% | 100.0% | 28.93 s | $0.0211 | Unsupported |
| B · Fixed dense | 57.3% | 61.1% | 9.65 s | $0.0037 | 53.3% |
| **C · Fixed hybrid** | **85.3%** | 97.8% | **8.15 s** | **$0.0030** | **80.0%** |
| D · Dynamic hybrid | 76.0% | 91.1% | 9.87 s | $0.0039 | 68.0% |

At 5,000 tools, C achieved **97.8% live API exposure recall**, **9.54 s P95**, and **$0.0030** mean cost. The separate fresh retrieval-only study measured **90.4% Recall@6** and **92.3% adaptive coverage** at 5,000. A passed the 1,002-definition preflight and the 5,002-definition payload exceeded model context. P95 includes request pacing waits for resumed trials, and concurrency differed during recovery. The timings describe observed runs.

Across 450 paired C/D cases, C succeeded on 381 and D on 332. In 37 system-search cases D called executable-tool discovery and finished without system evidence. Tool availability, task routing, invocation, and evidence all contribute to success. [Matched metrics](artifacts/llm-benchmark-consolidated/matched_strategy_metrics.csv) · [Raw matrix](artifacts/llm-benchmark-consolidated/task_trials.json) · [Failure analysis](RETRIEVAL_QUALITY.md)

## Framework trade-offs

Direct schema exposure offers simple orchestration and grows context cost with the catalogue. A separate vector-search service can support higher load and adds an operational dependency. Framework-managed graphs offer reusable checkpoint primitives. Here, the custom Responses harness exposes authorization, confirmation, recovery, and dynamic schema behavior directly. PostgreSQL consolidates transactional state and retrieval at the measured scale.

## Security and reliability

The executor uses tenant- and actor-bound access, reviewed schema and origin policies, argument validation, confirmation bound to request fingerprints, and persisted idempotency and dispatch state. Ambiguous writes reconcile through approved reads or enter review. External output is untrusted data. RAG and system search use distinct scoped stores, and traces omit credentials. The reviewer setup uses a loopback service and fixture credentials. [Dependency assessment](DEPENDENCY_AUDIT.md)

## Known limitations

The PayPal catalogue covers 17 executable mock operations. Live Sandbox contracts, production credentials, deployment-level tenancy controls, and background workers remain unverified or out of scope. Mock provider state is in memory. Reporting fixtures cover a bounded page and an explicit gross-sales definition. The benchmark covers one pinned model, one replicate per case, and synthetic distractors alongside reviewed definitions.

## Production scaling roadmap

Add production identity, scoped secret storage and database row policies. Move dispatch and reconciliation to durable workers and isolate provider quotas per tenant. Profile exact retrieval as the catalogues grow, then validate approximate indexes and ranking latency under concurrent operation. Expand PayPal contract coverage through explicit Sandbox tests before enabling additional routes. Revalidate dependency posture and model compatibility before exposing the service beyond a reviewer environment.

[Solution PDF](output/pdf/ToolScale-Solution.pdf) · [Editable document source](docs/ToolScale-Solution.html) · [Repository readiness](SUBMISSION_READINESS.md) · [Implementation status](IMPLEMENTATION_STATUS.md)

[Third-party sources and publication scope](THIRD_PARTY_NOTICES.md)
