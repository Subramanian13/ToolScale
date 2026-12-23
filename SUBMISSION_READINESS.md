# ToolScale engineering review

## Why the dynamic arm underperformed

The fixed and dynamic arms share the hybrid ranker and mock executor. Their entry paths differ. C supplies one fixed shortlist before its first model call. D starts with the permanent tools and lets the model choose when and how to request executable schemas. The paired comparison keeps the case and catalogue size identical and records the actual exposed definitions, selected tools, parameters, and terminal state from PostgreSQL.

- In 37 fixed-only wins on system questions, D called `discover_tools` as its only meta-tool. For example, on `system-02` at 1,000 tools, C called `search_system(kind="capabilities", query="invoice")`. D searched to load executable “invoice capabilities”. That discovery result carried no system evidence, so the final evidence check rejected the completion. This was the largest recurring gap.
- In 12 fixed-only wins, D never exposed every required API schema. In nine more, the expected schemas appeared and the required action sequence still did not run. For example, `balance-07` at 1,000 tools ended with a clarification before the balance schema appeared. `send-07` exposed the required invoice tool, yet D asked which provider owned the invoice.
- In 13 fixed-only wins, D used the expected operation sequence and failed the argument oracle. One recurring issue was the inclusive reporting boundary. On `sales-10` at 1,000 tools, C used November 30 at 23:59:59 UTC and D used December 1 at 00:00 UTC. Both got the same November-only fixture totals. The unchanged oracle required a November 30 end date.
- Three other fixed-only wins had a different terminal status, and four failed the final-content or side-effect oracle after the expected action sequence. These groups describe the first observable mismatch under the stated ordering and can hide downstream errors.

Across 450 paired C/D cells, C succeeded on **381 (84.7%)** and D on **332 (73.8%)**. C alone succeeded on 78 cells and D alone on 29. On the 60 system-search cells, C succeeded on 60 and D on 23. The remaining 390 cells yielded 321 C successes and 309 D successes. This breakdown keeps official scores intact and shows how much of the aggregate gap sits in one category. D averaged 3.00 model turns per cell and C averaged 2.16.

These differences cannot be attributed to ranking alone. The 5,000-tool frozen retrieval-only results reached 90.4% initial Recall@6 on the fresh requests and 92.3% with adaptive exposure. Live D must also select the right meta-tool, form a useful search, dispatch the operation, and return admissible evidence.

**Architecture recommendation.** Use C as the default for routine operational requests. Keep D as a bounded follow-up when a required schema is absent, the initial shortlist is ambiguous, or an intermediate result identifies a new capability. Route capability and documentation questions through their evidence-producing tools. Preserve the authorization, approval and replay boundaries for every exposure mode. Standardize reporting-window semantics before scoring date parameters, and tag system routing, schema exposure and execution separately so the next benchmark can isolate their effects.

## Repository audit

- The PostgreSQL-backed suite passed **16 tests**. TypeScript checking, the production Vite build, Compose validation, Python compilation and setup-script syntax passed.
- The npm lockfile scan reported zero advisories. The historical Python audit reported 28 advisory records across four packages. The reviewer lockfile now uses Sentence Transformers 6.3.0, Transformers 5.25.0 and Torch 2.13.0, and Pillow dropped out of the graph. The final Python scan returned zero known findings in 96 audited packages. The benchmark pins are archived. [Dependency assessment](DEPENDENCY_AUDIT.md) · [Final Python audit](artifacts/repository-audit/python-audit-final.txt) · [npm audit](artifacts/repository-audit/npm-audit.json)
- The initial release-candidate secret scan flagged the README's documented local reviewer token. The curl example now reads the reviewer token from a shell variable. The final redacted Gitleaks scan of 173 staged files reported zero findings. The scan scope excludes the real local `.env`, virtual environment, caches and generated frontend build. The workspace has no Git history to scan. [Secret scan](artifacts/repository-audit/gitleaks.txt)
- The native resume surfaced a cold-start concurrency issue when multiple calls tried to initialize the local cross-encoder. Warming the pinned model once before starting the batch resolved it. This is a deployment limitation of the current runner and the application ranker initialization was left as measured.
- The benchmark uses one provider-model snapshot, one mock-backed suite with paraphrases, and one replicate per scored cell. Sandbox provider contracts and production identity, connection and secret management remain outside the verified scope.


## Final benchmark record

The authenticated recheck succeeded. The resume scored 179 of 179 pending trials and preserved the 1,546 prior scores. The consolidated matrix has **1,725/1,725 supported trials scored (100.0%)**, with **$2.01** in incremental measured API usage, including the availability probe. The 5,000-tool direct arm remains unsupported for the tested schema payload. The spend guard reserved requests at uncached rates before sending and charged the returned input, cached input and output usage against its $3.45 internal threshold. The estimate uses the reported model usage and published prices. [Budget record](artifacts/llm-benchmark-consolidated/resume_verification.json) · [Published prices](https://developers.openai.com/api/docs/models/gpt-5.4-mini)

| Catalogue | Strategy | Matched cases | Task success | API exposure recall | P95 | Mean input / output tokens | Mean API cost |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | A | 75 | 74.7% | 100.0% | 28.93 s | 203,115 / 248 | $0.0211 |
| 1,000 | B | 75 | 57.3% | 61.1% | 9.65 s | 3,529 / 288 | $0.0037 |
| 1,000 | C | 75 | 85.3% | 97.8% | 8.15 s | 2,653 / 234 | $0.0030 |
| 1,000 | D | 75 | 76.0% | 91.1% | 9.87 s | 3,510 / 303 | $0.0039 |
| 5,000 | B | 75 | 53.3% | 41.1% | 10.33 s | 3,941 / 305 | $0.0041 |
| 5,000 | C | 75 | 80.0% | 97.8% | 9.54 s | 2,697 / 237 | $0.0030 |
| 5,000 | D | 75 | 68.0% | 96.7% | 11.12 s | 3,588 / 304 | $0.0038 |

API exposure recall measures expected API operations appearing in the live schemas at any turn. It covers API-bearing cases only. A exposes the full permitted set where the payload fits. Latency and cost measurements include the original or resumed run that provided each score. Paced A retries include wait time, and retries ran at lower concurrency. Treat these latency figures as measured execution conditions, with no controlled attribution of the full latency difference to ranking. [All matched metrics](artifacts/llm-benchmark-consolidated/matched_strategy_metrics.csv) · [All benchmark cells](artifacts/llm-benchmark-consolidated/strategy_summary.csv) · [Paired traces](artifacts/llm-benchmark-consolidated/paired_C_D_traces.csv)

**Readiness.** The local technical review packet is ready, with reproducible benchmark summaries, preserved source attempts and trace references, and documented constraints. The historical dependency findings are documented and cleared from the updated lockfile scan. Model trust, cold-start concurrency and live provider validation remain deployment concerns. Commit and publication checks require a version-controlled submission workspace.

## Final submission checks

The updated dependency set passed the documented quick-start and six scripted mock scenarios. A freshly rebuilt index reproduced frozen fresh-set recall at every measured cutoff at 5,000 tools. The five-page PDF was visually inspected, both screenshots were captured from the local mock UI, and workspace-relative documentation links resolved. Original artifact hashes and the held-out and fresh fixture digests matched. Rebuildable project caches and installed dependency directories were removed after verification. The local PostgreSQL trace volume and submitted results were retained.

[Solution source](docs/ToolScale-Solution.html) · [Rendered PDF](output/pdf/ToolScale-Solution.pdf) · [Updated runtime verification](artifacts/repository-audit/final-lock-retrieval/summary.csv)

The final secret scan found zero leaks in 191 staged files, including extracted solution PDF text. Documentation verification resolved 59 workspace links and returned HTTP 200 for all 32 public sources checked before adding these audit references. [Final secret scan](artifacts/repository-audit/gitleaks-submission.txt) · [Link verification](artifacts/repository-audit/documentation-links.json)

## Published repository

[ToolScale on GitHub](https://github.com/Subramanian13/ToolScale) includes the audited source, fixture datasets, benchmark evidence, screenshots and final solution. The clean publication checkout passed the keyless local scripted-demo setup, all six mock demos, and 16 PostgreSQL-backed tests.
