# Third-party sources and publication scope

## PayPal operation metadata

The benchmark uses a separately maintained inventory of public PayPal operation facts. The included JSON records HTTP methods, URL path templates, short operation labels and categories, source provenance, and counts. The application implements its own validation contracts, aliases, and stateful mock behavior. None of the upstream collection's example payloads, scripts, authorization settings, environment values, or long-form descriptions are included.

The [pinned PayPal Postman backup](https://github.com/paypal/postman-collections/blob/f0f3f860c0281c978d8d9c1bccf97c56b88daa88/Collections/PayPal_Public_APIs.json) identifies the operations. No license was declared by that repository or found in the pinned revision. The source collection remains linked and its export is excluded. This release makes no grant of rights over the source collection. PayPal and Postman names identify the referenced services. [U.S. Copyright Office guidance on functional information and short labels](https://www.copyright.gov/circs/circ33.pdf)

## Evaluation datasets and dependencies

The prompts, mock entities, synthetic distractors, screenshots, and recorded benchmark results were created for ToolScale using mock providers. The benchmark includes no live PayPal account records or bundled third-party evaluation dataset. Submitted artifacts include curated benchmark records and trace extracts. The original assignment, environment files, private request logs, database contents, and model caches are excluded.

Packages and pinned inference models are fetched separately during setup. Their source, weights, wheels, and package bundles are excluded from this repository and retain their respective terms. [Embedding model](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) · [Reranker](https://huggingface.co/cross-encoder/ms-marco-TinyBERT-L2-v2)
