# Phase 1E design: retrieval and grounded answers

**Status:** keyword search and grounded answers are built; see [ARCHITECTURE.md](ARCHITECTURE.md). Answers use keyword search only. Everything about embeddings is still a proposal, and so is row-level security. Prices were read on 24 December 2026.

## Recommendation

Keep everything in PostgreSQL and build it in two steps, each measured before the next:

1. **1E.1 Keyword retrieval.** Chunks and PostgreSQL full-text search. No new service, no cost, and no document text leaves the server until someone asks a question.
2. **1E.2 Semantic retrieval.** Add pgvector and embeddings, combined with keyword search. Keep it only if it finds clearly more on the evaluation set.

## Vector storage

| Option | Assessment |
|---|---|
| **pgvector** (recommended) | Same transactions, foreign keys, backups and owner filter as the documents. Deleting a document removes its vectors in the same commit. Needs the `pgvector/pgvector:pg17` image instead of `postgres:17`, or a host that offers the extension. |
| Qdrant, Weaviate, Milvus | A second database to secure, back up and keep in step with deletions. Not justified: PostgreSQL meets every requirement at the expected size. |
| FAISS or files | No transactions, ownership or concurrent updates. |

Reconsider a separate engine if one owner passes about a million chunks, or if measured search time exceeds the target after indexing.

## Embedding model

| | OpenAI `text-embedding-3-small` | Local `bge-m3` |
|---|---|---|
| Price | $0.02 per million tokens | No fee, but more server memory |
| Size | 1,536 dimensions | 1,024 dimensions, about 2.3 GB of weights |
| Privacy | Indexing sends the **full text** to OpenAI | Indexing stays on the server |
| Operation | A network call | A model runtime in the worker image and slower indexing without a GPU (not measured) |

Start with OpenAI behind an `EmbeddingProvider` interface. Local embeddings do not keep content away from OpenAI by themselves: analysis and answering also send text. Choose local if policy forbids sending *whole* documents, or if it scores better in your languages. Test both on your own documents before committing, because changing models means embedding everything again.

## Data model

```
documents         + UNIQUE (id, owner_id)
document_chunks   id, document_id, owner_id NOT NULL, index_version, ordinal,
                  char_start, char_end, page_start, page_end, heading, body, tsv
                  FOREIGN KEY (document_id, owner_id)
                    REFERENCES documents (id, owner_id)
                    ON UPDATE CASCADE ON DELETE CASCADE
                  UNIQUE (document_id, index_version, ordinal)
chunk_embeddings  chunk_id FK CASCADE, owner_id, model, embedding halfvec(1536)
index_jobs        one row per document and version, with the same lease rules as analyses
questions         owner_id, question, scope, status, answer, model, prompt_version, tokens
question_citations question_id, chunk_id, document_id FK CASCADE, quote, char_start, char_end
```

The combined foreign key makes it impossible to store a chunk under the wrong owner. Assigning a legacy document to a user updates its chunks automatically.

## Chunking

- Chunk `raw_text` itself, not the cleaned text used by analysis, so stored offsets always point into the stored document.
- About 1,500 characters with 200 overlap, breaking at paragraphs and never across a PDF page. Analysis chunks (4,000) are too coarse for a citation.
- Store the nearest heading separately and search it with the body. Do not mix it into the quoted text.
- Compare 800, 1,500 and 2,500 characters on the evaluation set.
- Tables lose their layout in text extraction. Questions about table cells will be weaker.

## Retrieval and tenant isolation

1. The API takes the owner from the session, never from the request.
2. If documents are named, each must belong to that owner, otherwise 404.
3. One repository function runs every search, takes `owner_id` as a required argument and filters **inside** the SQL of both searches, before ranking.
4. Chunks are read again with the owner filter before they go into a prompt, and once more when citations are shown.
5. Row-level security as a second barrier. This needs a separate, non-owner database role for the application, which does not exist today.

Search is exact within one owner's rows at first. Exact search has full recall and no cross-tenant side effects. Add an HNSW index, partitioned by owner, only when measured latency requires it: a shared approximate index lets one tenant's data affect another's recall and speed.

**Combining:** take the top 30 from each search, merge with reciprocal rank fusion, and send the top 8 chunks. No reranker at first; it adds a model or a paid call. Add one only if the right chunk is usually in the top 30 but not in the top 8.

**Languages:** PostgreSQL has text search rules for English, Hindi, Nepali and Tamil, but none for Marathi, which would use plain word matching. The mix of languages in your documents decides how much semantic search will help.

## Answering

1. The API stores the question and returns 202. A separate worker pool handles questions, so a long analysis cannot block them.
2. If nothing relevant is found, answer "The documents do not contain enough information" without calling the model.
3. The model receives numbered chunks as untrusted data and returns statements, each with a chunk number and an exact quote.
4. The server checks every quote against that chunk and every number against the quote, and drops statements that fail. If none remain, it gives the insufficient-evidence answer.
5. Each citation links to the document, page and character range.

This proves that quotes are real and belong to the user. It does not prove that the reasoning is right. A hostile document can still influence the wording, but the model has no tools and sees only one owner's text, so it cannot reach other data.

## Re-indexing, upgrades and deletion

- `index_version` covers the chunking rules and the embedding model. Indexing the same document and version twice changes nothing.
- An upgrade builds the new version beside the old one, compares both on the evaluation set, switches a setting, then deletes the old version. Search never mixes versions.
- A new vector size needs a new column or table through a migration.
- Deleting a document deletes chunks, vectors and citations in the same transaction. **Stored answers that cite it must be deleted too**, because they contain its text.
- An index job whose document was deleted fails its foreign key and stops.

## Evaluation

At least 50 questions on real documents, reviewed by a person: single-document, cross-document, unanswerable, and attempts to reach another user's text.

| Metric | Proposed minimum |
|---|---|
| Right chunk in the top 8 | 0.85 |
| Statements whose citation really supports them (judged by a person) | 0.95 |
| Unanswerable questions correctly refused | 0.90 |
| Text from another owner, in any stage | 0 |

## Cost and size

Assumes 100 pages of 3,000 characters and 4 characters per token. Hindi and Marathi can use several times more tokens.

| | Estimate |
|---|---|
| Embed one 100-page report | $0.0015 |
| Embed 1,000 such reports | $1.50 |
| 1,000 questions with `gpt-6-luna` (3,700 tokens in, 500 out) | $0.62 plus any reasoning tokens |
| Storage for 1,000 reports (200,000 chunks) | about 0.6 GB of vectors and 1 GB of text and keyword index |

**Measured on this PC:** keyword search in one owner's share of 240,000 synthetic chunks (100 owners) took 11 ms at the median and 29 ms at the 95th percentile; the table used 924 MB. Vector search has not been measured, because pgvector is not installed here.

Sources: [OpenAI pricing](https://developers.openai.com/api/docs/pricing), [gpt-6-luna](https://developers.openai.com/api/docs/models/gpt-6-luna), [pgvector](https://github.com/pgvector/pgvector).
