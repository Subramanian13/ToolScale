# Retrieval quality and native-agent verification

## Baseline failure analysis

The failure unit is one expected operation missing from an initial top-six list. A two-step case can contribute two misses. The archived baseline is the original held-out run. The diagnostic script reconstructs pre-rerank RRF order from recorded scores and compares it with the final rank.

| Tools | Dense generation / ranking misses | Hybrid generation / below rerank pool / reranker demotion / other shortlist misses |
| ---: | ---: | ---: |
| 10 | 0 / 0 | 0 / 0 / 0 / 0 |
| 50 | 0 / 5 | 0 / 0 / 1 / 0 |
| 100 | 0 / 8 | 0 / 1 / 2 / 0 |
| 500 | 8 / 11 | 3 / 5 / 4 / 1 |
| 1,000 | 14 / 9 | 5 / 3 / 5 / 1 |
| 5,000 | 20 / 8 | 9 / 3 / 4 / 1 |

“Generation” means absent from the archived candidate union. “Reranker demotion” means RRF initially had the expected tool in the top six and pairwise reranking moved it below six. “Below rerank pool” means present in the candidate union without a reranker score. The counts and all affected rows can be reproduced from [failure diagnostics](artifacts/retrieval-diagnostics/failures.csv).

| Size | Actual query | Missing expected tool | Retrieved examples and diagnosis |
| ---: | --- | --- | --- |
| 50 | Show gross completed sales for November 2026 UTC, by currency. | PayPal List transactions | “Show buyer dispute for gift card sales via seller center” ranked first. The reranker demoted List transactions to rank 7. |
| 100 | Deliver billing draft INV-DEMO to the customer. | PayPal Send invoice | “Create draft invoice” and “Send reconciliation case for customer support via seller center” ranked first and second. Send invoice was rank 23, outside the rerank window. |
| 500 | Return the account balance breakdown. | PayPal List all balances | “Refund merchant balance for subscription recovery via seller center” ranked first. The expected balance read fell to rank 7 after reranking. |
| 1,000 | Read the current merchant account balances. | PayPal List all balances | “Show merchant balance for merchant billing via test ledger” and five other synthetic balance variants displaced it. The reranker moved the expected tool from the fused top six to rank 7. |
| 1,000 | Deliver billing draft INV-DEMO to the customer. | PayPal Send invoice | “Send invoice for customer support via partner portal” and “Send order payment for merchant billing via storefront” led the shortlist. The canonical route never entered the candidate union. “Deliver billing draft” is the customer vocabulary and the provider title is “Send invoice.” |
| 1,000 | Show gross completed sales for November 2026 UTC, by currency. | PayPal List transactions | Top choices included “Show merchant balance for gift card sales via seller center” and “Show buyer dispute for gift card sales via seller center.” Category text supplied a misleading sales match. The expected reporting route never entered the union. |
| 5,000 | Return the account balance breakdown. | PayPal List all balances | Six synthetic “Refund merchant balance” tools ranked above it. The reranker demoted the expected read to rank 19. The read/write mismatch illustrates the need for an operation-intent signal. |
| 5,000 | Using our customer directory, check user_123 for an open buyer dispute. | Directory Resolve customer transactions, then PayPal List disputes | The Directory lookup was first. The remaining shortlist included “Create buyer dispute for customer support via test ledger” and other claim lookalikes. The required PayPal read ranked 20. Finding the prerequisite alone left the task incomplete. |
| 5,000 | Deliver billing draft INV-DEMO to the customer. | PayPal Send invoice | “Send billing credit for customer support via seller center” and “Send invoice for merchant billing via seller center” led the shortlist. The expected tool again missed generation. |

The baseline dense model repeatedly favored neighboring domain vocabulary. Synthetic tooling repeats common action words across thousands of channel and domain variants, allowing near-duplicates to occupy every slot. The original documentation describes provider behavior but had limited operation synonyms and sparse prerequisite vocabulary. The development metadata ablation measures the influence of enrichment alongside the candidate and reranker causes established from the traces.

## Development and freeze protocol

The original 100-case suite is intact. The development study uses its 15 API-bearing development requests plus five supplemental development chains. All measured variants share the same inputs within each size. Twelve configurations cover dense and old hybrid baselines, enrichment, deterministic normalization, soft service/category candidate lanes, explicit clause decomposition, 30/60/100 generation pools, 0/20/50 cross-encoder depth, and fixed/adaptive exposure. A follow-up weight trial compares a light cross-encoder contribution against the original heavier blend. [Development ablations](artifacts/retrieval-development/summary.csv) · [Light reranker trial](artifacts/retrieval-light-rerank/summary.csv)

| 5,000-tool development configuration | Recall@3 | Recall@6 | Recall@10 | Recall@20 | P95 retrieval |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dense baseline | 22.5% | 25.0% | 25.0% | 35.0% | 118 ms |
| Previous hybrid | 35.0% | 37.5% | 42.5% | 57.5% | 167 ms |
| Candidate retriever without enrichment | 52.5% | 62.5% | 72.5% | 87.5% | 301 ms |
| Enrichment + normalized query | 85.0% | 95.0% | 95.0% | 95.0% | 201 ms |
| Soft metadata + decomposition + RRF | 90.0% | 90.0% | 90.0% | 90.0% | 281 ms |
| Stronger cross-encoder weight 0.25, depth 20 | 82.5% | 85.0% | 90.0% | 95.0% | 314 ms |
| Selected weight 0.06, depth 20 | 90.0% | 90.0% | 90.0% | 90.0% | 295 ms |

The enrichment/reformulation-only variant won on fixed Recall@6 at 5,000. The chosen configuration reached 90% at both 1,000 and 5,000, preserved service hints, and supported dynamic multi-step exposure. The prior heavy blend fell to 87.5% and 85% at those sizes. Increasing the generation window from 30 to 100 with the heavy blend left 5,000-tool Recall@6 unchanged at 85%. Reranking 50 instead of 20 recovered five percentage points with the heavy blend and raised P95. The newer light blend retained that recall at depth 20.

The frozen policy uses 60 candidates per global lane, soft service/category signals, clause decomposition, diversity across near-duplicate operation categories, and a 20-candidate reranker with a 0.06 contribution. B uses its original fixed dense shortlist. C uses the improved ranker with six tools fixed for the run. D can expose up to ten when the query decomposes or scores are close, and the agent can rediscover up to three times. Discovery operates only on the authorized catalogue. Hints affect rank while keeping other services eligible. [Profile and fresh-suite digest](artifacts/retrieval-frozen/freeze.json)

The retrieval-only token counts encode serialized API function definitions with `o200k_base`. They exclude provider framing and permanent tools. The real-agent benchmark uses provider-reported input/output/cache usage across turns. The development follow-up-query metric uses an authored follow-up intent for a controlled retrieval test. Native D chooses its own follow-up queries.

The 26 fresh requests were separately authored before tuning with new wording and task combinations. They are a new local test set over the same fixture operations, with five multi-step requests. The historical held-out set is useful for paired comparison and was already inspected for diagnostics. Neither set informed the frozen weight selection.

## Native verification protocol

The provider accepted the pinned GPT-5.4 mini snapshot with 12, 52, 102, 502 and 1,002 function definitions. It rejected the 5,002-definition payload with `context_length_exceeded` and HTTP 400. This is the limit observed for that request shape. [Authenticated probes](artifacts/llm-preflight/preflight.csv)

The eight-trial native smoke run used two development prompts across A–D at 10 tools. It consumed approximately **USD 0.02047** at the published model rates. Per-case P95 was roughly **2.6–7.0 seconds** across strategies. Larger A requests carry many more schema tokens, so the small smoke cost is not a per-case estimate for every size. [Smoke measurements](artifacts/llm-smoke-baseline/strategy_summary.csv) · [Model pricing](https://developers.openai.com/api/docs/models/gpt-5.4-mini)

The final native verification passed all six reviewer demonstrations plus system capability search and the injected committed-write/lost-response case. PayPal operations ran against the stateful mock. It covered a draft returned by the provider, approval of both writes, one dispatch after a lost response, source-backed documentation, and live native discovery/function calling. An earlier run exposed two issues: valid evidence IDs embedded in descriptive text were rejected by exact matching, and the dispute tool accepted a generic OPEN state that the mock did not recognize. The final checks allow referenced evidence only when it matches a known ID or URL and validate provider dispute states before dispatch. System search now matches normalized capability terms. [Native demo traces](artifacts/llm-demos-final/native_demos.csv)

## Frozen retrieval results on fresh requests

| Tools | Recall@3 | Recall@6 | Recall@10 | Recall@20 | Adaptive recall | P95 | Mean schema tokens at 3 / 6 / 10 / 20 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 10 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 44.1 ms | 451 / 871 / 1,575 / 1,575 |
| 50 | 98.1% | 100.0% | 100.0% | 100.0% | 100.0% | 55.8 ms | 413 / 781 / 1,321 / 2,564 |
| 100 | 94.2% | 100.0% | 100.0% | 100.0% | 100.0% | 56.3 ms | 407 / 788 / 1,317 / 2,571 |
| 500 | 90.4% | 90.4% | 100.0% | 100.0% | 100.0% | 82.1 ms | 401 / 782 / 1,313 / 2,551 |
| 1,000 | 90.4% | 90.4% | 92.3% | 98.1% | 92.3% | 99.2 ms | 407 / 780 / 1,299 / 2,556 |
| 5,000 | 86.5% | 90.4% | 92.3% | 94.2% | 92.3% | 307.3 ms | 409 / 787 / 1,292 / 2,531 |

At 5,000 tools, the fresh-set dense and previous-hybrid baselines recorded 15.4% and 46.2% Recall@6. The frozen profile reached 90.4% at six and 92.3% with adaptive exposure. The adaptive shortlist averaged 920 serialized schema tokens, compared with 787 at six. On the inspected historical held-out data, Recall@6 rose from 73.3% to 97.8% at 1,000 and from 66.7% to 97.8% at 5,000. The paired historical comparison improved 16 of 45 cases at 5,000 with zero regressions at Recall@6. The fresh test is the confirmation result. These are single-pass macro averages across queries, weighted equally per query, and timings use the local machine with a warmed embedding index. [Fresh results](artifacts/retrieval-fresh/summary.csv) · [Historical comparison](artifacts/retrieval-frozen/heldout/summary.csv)

### Remaining misses and rediscovery

Four of the fresh queries missed at least one expected operation at 5,000 tools with fixed K=6. The expected balance tool ranked 88 for “Finance needs the USD merchant wallet’s spendable amount on the opening dashboard”, behind refund-named distractors. It ranked 9 in the wallet-plus-invoice request, which adaptive expansion recovered. In the browse-then-inspect dispute request, the case-detail tool ranked first and the listing tool ranked 20. In the transaction-ledger-plus-balance request, reporting ranked second and the balance tool ranked 73. These errors persist after freezing and indicate where action-intent ambiguity and second-step coverage still matter. [Remaining fresh misses](artifacts/retrieval-fresh/misses_at_5000.json)

Across the five development chains, a separate authored follow-up query recovered **100%** of expected operations in the union at both 1,000 and 5,000 tools. Combined retrieval P95 was 230 ms and 509 ms respectively. In a native probe, the model called discovery twice and the live trace showed three different exposed schema lists, including the initial list with no API functions. It resolved the app customer to TX-1 and then found PayPal dispute PP-D-DEMO. [Controlled follow-up](artifacts/retrieval-frozen/development/summary.csv) · [Native rediscovery](artifacts/llm-rediscovery/native_demos.csv)

## Initial native benchmark and paced recovery

The GPT-5.4 mini benchmark attempted **1,725** supported strategy/case cells from the 75 held-out prompts. The first pass yielded **1,514** scored outcomes. A paced retry at up to 1.75 million estimated tokens per minute recovered **32**, bringing the result to **1,546 scored** and **179 unscored**. The final minimal authenticated request returned HTTP 429 with `project_spend_limit_exceeded`. At 5,000 tools, A separately remains unsupported for the tested schema payload. [Quota probe](artifacts/llm-benchmark-final/quota_probe.json)

Reported usage across the original attempts and 71 saved paced retries costs approximately **USD 6.29** at the published rates. The estimate excludes the individual probes and demos. The CSV records tool-sequence accuracy, parameter accuracy, P50/P95, input and output tokens, and estimated cost per cell. First-pass and retry traces remain distinct. [Combined measurements](artifacts/llm-benchmark-final/strategy_summary.csv) · [First pass](artifacts/llm-benchmark/strategy_summary.csv) · [Paced retry trials](artifacts/llm-recovery/retry_trials.csv)

| Catalogue size | A direct | B fixed dense | C fixed hybrid | D dynamic hybrid |
| ---: | ---: | ---: | ---: | ---: |
| 10 | 63/75 (84.0%) | 61/75 (81.3%) | 66/75 (88.0%) | 54/75 (72.0%) |
| 50 | 60/75 (80.0%) | 61/75 (81.3%) | 61/75 (81.3%) | 57/75 (76.0%) |
| 100 | 61/75 (81.3%) | 56/75 (74.7%) | 66/75 (88.0%) | 57/75 (76.0%) |
| 500 | 41/56 (73.2%) | 48/75 (64.0%) | 64/75 (85.3%) | 56/75 (74.7%) |
| 1,000 | 7/12 (58.3%) | 43/75 (57.3%) | 64/75 (85.3%) | 57/75 (76.0%) |
| 5,000 | Unsupported | 40/75 (53.3%) | 45/53 (84.9%) | 0 scored |

Each number is successful tasks over scored cases. The 179 unscored cells comprise A at 500 (19) and 1,000 (63), and C (22) and D (75) at 5,000. Cells with incomplete or nonmatching coverage are descriptive. The full 75-case comparisons support B–D through 1,000 tools. C reached 85.3% vs B at 57.3% and D at 76.0% at 1,000 tools. At that size, strict tool-sequence accuracy was 69.3%, 93.3% and 85.3% for B/C/D respectively. Parameter accuracy on their parameter-bearing cases was 48.6%, 97.1% and 85.7%. P95 was 9.65 s, 8.15 s and 9.87 s. The measurement is a single replicate over a mock fixture suite, including paraphrases within task groups. A’s 500-tool combined timing includes pacing waits, so its first-pass durations are the comparable simultaneous-run measurement.

## Consolidated benchmark

The authenticated recheck succeeded. The resume scored 179 of 179 pending trials and preserved the 1,546 prior scores. The consolidated matrix has **1,725/1,725 supported trials scored (100.0%)**, with **$2.01** in incremental measured API usage, including the availability probe. The 5,000-tool direct arm remains unsupported for the tested schema payload. The earlier counts above are retained as the historical first checkpoint. [Consolidated results](artifacts/llm-benchmark-consolidated/strategy_summary.csv) · [Architecture findings and submission audit](SUBMISSION_READINESS.md)
