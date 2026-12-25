# Architecture

```mermaid
graph LR
  Browser -->|HTTPS| Caddy
  Caddy -->|/api/*| API[FastAPI]
  Caddy -->|everything else| Web[Next.js]
  API --> PG[(PostgreSQL)]
  API --> Files[(document volume)]
  Worker[Analysis workers] --> PG
  Worker -->|document text| Gemini[Google Gemini]
  Answerer[Question worker] --> PG
  Answerer -->|matching passages| Gemini
```

One server runs everything through Docker Compose. The API never calls Gemini and does not hold the key; the workers do. They use Gemini's OpenAI-compatible API, so the settings are named `OPENAI_...` and another compatible service can replace it.

## Decisions

| Decision | Why |
|---|---|
| The `insights` row is the job | History and queue cannot disagree. `FOR UPDATE SKIP LOCKED` gives safe claiming without Redis. |
| `attempts` is a fencing token | A worker that stalls past its lease cannot overwrite the attempt that replaced it. |
| Retry only 429 and 5xx, per call | Those answers are not billed. A timeout or dropped connection may have been, so it is not repeated. |
| A crashed job runs at most twice | `ANALYSIS_MAX_ATTEMPTS` limits what a crash can cost. The second run pays for all chunks again. |
| PDF text is read in a child process | It has a time limit, a memory limit on Linux, and no secrets in its environment. |
| Files on a Docker volume | Right for one server. More than one API server needs an S3 adapter behind `app/storage/`. |
| One origin for web and API | The session cookie is `SameSite=Strict`, so the two must share a site. |

`vercel.json` predates this design and is not used. The workers and the document volume cannot run on Vercel functions.

## Analysis lifecycle

`queued` → `processing` → `completed`, `failed` or `cancelled`. One queued or running analysis per document is enforced by a unique index.

1. The API checks ownership and the daily limit, inserts a `queued` row and answers 202.
2. A worker claims it, takes a lease on the database clock, and renews the lease before each provider call.
3. If the worker dies, the lease expires and the next worker requeues the job.
4. Cancelling changes the status. The worker notices before its next call and stops.

## Long documents

A document is split into chunks of up to 8,000 characters, one provider call each, plus one call for the summary.

| Limit | Default | When it is reached |
|---|---|---|
| Upload | 10 MB | 413 |
| Extracted text | 5 million characters | The document is marked failed |
| Chunks | 150, more than 300 full pages | 413 before queueing |
| Estimated maximum cost | $1.00, about 65 full pages at the paid Gemini price | 413 before queueing |
| One provider call | 180 seconds, 8,192 output tokens including thinking | The analysis fails |
| One run | 3,600 seconds | The analysis fails |

Before each call the worker saves the finished chunks in `insights.result_json`. After a crash, restart, failure or cancellation, the next run continues from them, so at most the interrupted call is paid for twice. Saved parts are used only if the text, prompt, model and chunk settings are the same. They stay on the failed or cancelled row until they are used or the document is deleted, and the API never returns them.

The cost estimate counts one input token per byte and the full output limit for every call, so it is normally several times too high. It assumes the configured prices are current, that 429 and 5xx answers are free, and that the summary call receives no more than the other calls could write.

## Evidence rules

Document text is sent as a separate user message, never joined to the instructions. After each answer the engine:

- drops findings whose quote is not in the document, is shorter than 12 characters, or that mention a number the document lacks;
- drops figures whose value is not inside their own quote, and entities not named in the document;
- fails the analysis if the summary contains a quotation or number the document lacks;
- computes the page or line of each finding itself.

These rules prove a quotation exists. They do not prove the model understood it. Topics are not checked, and a hostile document can still influence the wording of a summary.

## Keyword search

Uploading a document splits its stored text into passages of up to 1,500 characters that never cross a PDF page. Each passage keeps its document, page, nearest heading and exact character range. Search returns passages only; nothing generates an answer.

- **Ownership:** the owner comes from the session and is part of the same `WHERE` clause as the text match. A foreign key on document *and* owner makes a passage under the wrong owner impossible.
- **Freshness:** PostgreSQL computes the search column from the text. Deleting a document deletes its passages through the foreign key. Rebuilding replaces them in one transaction, so readers see the old passages or the new ones.
- **Matching:** all terms must occur in one passage. If none has them all, passages with some of the terms are returned and marked `"match": "any"`. Quotation marks, `OR` and `-word` work.
- **Numbers:** `1,25,000`, `125000` and `१,२५,०००` are the same. `2025` finds `14/2025` and `2025-26`. Dates match as words, so `12 May 2026` does not find `12/05/2026`.

| Language | Support |
|---|---|
| English | Word forms: "policy" finds "policies" |
| Hindi | Word forms, also for English words in the same document. Common words are not ignored. |
| Marathi | **Exact words only.** PostgreSQL has no rules for it: `ग्रंथालय` does not find `ग्रंथालयांसाठी`. |
| Other scripts | Exact words only. A notice says so. |

Not supported: parts of words, spelling mistakes, synonyms, translation, and tables beyond their extracted words. Hindi and Marathi are told apart by frequent words, so a very short text may be treated as "other".

Hindi rules need PostgreSQL 14 or newer. `python scripts/search_benchmark.py` measures relevance and speed on synthetic data.

## Questions

`POST /api/questions` stores a question. The question worker (`python -m app.worker questions`) then:

1. finds up to 8 passages in the owner's documents, those with all the question's words first. If there are none, it answers "not enough information" without calling the provider;
2. sends the question and passages to the provider as data, apart from the instructions;
3. keeps a statement only if one of its quotations is really in the named passage and the statement's numbers are in its quotations. If none is left, the answer is "not enough information". Removed statements are counted and shown to the user;
4. stores each quotation with its document, page and exact character range.

A question makes at most one provider call. If the worker dies, the question fails and is not repeated, because the call may have been billed. One user can ask 100 questions in 24 hours.

Deleting a document deletes every answer that quotes it. A question whose document disappears while it is being answered fails without storing any of its text.

The check proves that a quotation exists. It does not prove that the statement follows from it. Retrieval uses keywords, so a question in different words than the document may find nothing.

## API

All routes need a session except login. Unsafe methods also need an allowed `Origin` and `X-CSRF-Token`. In development the full schema is at `/docs`.

| Route | Purpose |
|---|---|
| `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/session` | Session |
| `POST /api/documents/upload` | Upload PDF or UTF-8 text |
| `GET /api/documents`, `GET /api/documents/{id}?include_text=true`, `GET .../status` | Read |
| `DELETE /api/documents/{id}` | Delete the document, its analyses and its file |
| `POST /api/documents/{id}/analyze` | Queue an analysis (202) |
| `GET /api/documents/{id}/insights`, `.../latest`, `.../{insight_id}` | History and results |
| `POST /api/documents/{id}/insights/{insight_id}/cancel` | Cancel |
| `POST /api/search` | Passages matching `query`, optionally in one `document_id`. POST keeps search terms out of API logs. The page itself is `/search?q=...`, so that searches can be bookmarked. |
| `POST /api/questions` | Ask (202), then poll |
| `GET /api/questions`, `GET` or `DELETE /api/questions/{id}` | The 20 most recent questions, one question, delete |

Another user's document or question always looks like a missing one (404).

## Known limitations

- Search returns at most 50 passages and has no paging. The page shows the best 10. The API does not report where a word matched, so the page highlights only words exactly as typed. A passage reports the heading it begins under, which may not be the heading above the match.
- No semantic search: search and questions match words, not meaning. See the [design](PHASE_1E_DESIGN.md).
- Reports longer than about 65 full pages are refused with the default cost limit. `ANALYSIS_MAX_COST_USD=2.5` allows about 150. Longer ones have not been tested.
- `gemini-3.5-flash-lite` has completed one real analysis and answered a real question. That is not a measurement.
- Jobs run in order, so a few very long reports can keep every worker busy.
- No OCR: scanned PDFs are stored but cannot be analysed.
- An upload holds a database connection while its text is extracted. Many slow PDFs at once can delay other requests.
- Analysis quality has not been measured. See [EVALUATION.md](EVALUATION.md).
- The scripts in `pipeline/`, `models/` and `tracking/` are a separate ETL demo. They are not part of the deployed product.
