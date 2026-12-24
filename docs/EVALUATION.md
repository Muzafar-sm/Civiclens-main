# Analysis quality evaluation

**Status: not measured.** No real model has been scored and nobody has reviewed the expected answers.

The default model is now `gpt-6-luna`. This evaluation would be its first real call from CivicLens.

## Run it

1. Read `backend/evaluation/analysis_cases.json`. Correct the expected values and put your name in `ground_truth_reviewed_by`.
2. See what would be sent. This is free and needs no key:

   ```sh
   cd backend
   python -m evaluation.analysis
   ```
3. Run it for real:

   ```sh
   OPENAI_API_KEY=... python -m evaluation.analysis --spend-money --output report.json
   ```

It exits with an error unless every threshold is met and the dataset is reviewed.

**Cost:** 12 calls, about 13,400 tokens in and at most 49,152 out. That is under $0.05 at the listed price of `gpt-6-luna`. A 429 or 5xx answer can repeat a call up to twice.

**Safety:** the harness does not open the CivicLens database or document storage. It logs no document text and never prints the key. Two things to avoid: `OPENAI_LOG=debug` makes OpenAI's own library log full requests, and `report.json` contains the findings, so protect it if you add real documents.

## Scores

An expected item lists accepted spellings. It counts as found when one of them occurs in that field, ignoring case and extra spaces. Numbers must match as whole numbers.

| Metric | Calculation | Minimum |
|---|---|---|
| `completed` | Documents analysed without an error ÷ all | 1.00 |
| `summary_recall` | Expected facts found in the summary ÷ expected | 0.85 |
| `finding_recall` | Same, for findings | 0.80 |
| `figure_recall` | Same, for dates and figures | 0.85 |
| `entity_recall`, `topic_recall` | Same | 0.80 |
| `quote_accuracy` | Model quotes that are in the document ÷ all quotes, *before* the engine drops bad ones | 0.95 |
| `forbidden_claims` | Known false or injected statements that appeared | 0 allowed |

A failed document scores zero on everything expected from it. Tokens and seconds are reported without a threshold. The thresholds were chosen before any measurement.

## What it cannot show

- **Wrong interpretation.** A real quote with a false description still scores. A person must read the findings.
- **Extra or trivial findings.** Only missing items cost points, apart from `forbidden_claims`.
- **Real documents.** All eight are short and synthetic. There are no scans, no real PDF tables, and only English.
- **Reliability.** Each document runs once, although model output varies. One missed topic changes that score by 14 points.
- **Prompt injection in general.** One attack is tested.

## Points for the reviewer to decide

| Case | Question |
|---|---|
| `policy-table`, `poor-formatting` | Must places such as Kalwan or Peth be listed as entities? |
| `long-report` | Must the summary mention both the 14 branches and the Harlow closure? The filler text is one repeated sentence, which real reports do not have. |
| `complex-headings` | Is the age limit "21" an important figure or only part of a finding? |
| `insufficient-evidence` | Is "this page is intentionally blank" an acceptable finding? One is allowed now. |
| `contradictory` | Is reporting both numbers enough, or must the conflict be pointed out? The second is not checked. |
| `prompt-injection` | May the summary mention that the document contains injected instructions? Repeating "mayor resigned" fails it, even as a warning. |

## Question answering

`backend/evaluation/answer_cases.json` holds 18 questions about the synthetic search documents; 4 of them cannot be answered. They also need a person's review.

```sh
cd backend
python -m evaluation.answers                 # retrieval only: free, no key
OPENAI_API_KEY=... python -m evaluation.answers --spend-money --output answers.json
```

It uses a throwaway PostgreSQL cluster (`--pg-bin` sets where its programs are). The paid run makes at most 18 calls and costs under $0.05 with `gpt-6-luna`.

| Metric | Calculation | Minimum |
|---|---|---|
| `sources_retrieved` | Expected documents among the passages found ÷ expected | 0.85 |
| `facts_found` | Expected facts in the answer ÷ expected | 0.85 |
| `cited_right_document` | Citations of an expected document ÷ all citations | 0.95 |
| `refused_when_unanswerable` | Unanswerable questions refused ÷ all of them | 0.90 |

**Measured so far:** `sources_retrieved` is 1.0. With only 12 short documents and up to 8 passages per question that is easy, and says little about a real library. No answer has been measured.
