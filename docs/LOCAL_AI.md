# Free AI on your own computer

CivicLens works with any service that offers an OpenAI-compatible API. With [Ollama](https://ollama.com) the model runs on your computer: no cost, no key, and no document text leaves it.

## Set it up

```sh
ollama pull qwen3:4b                                    # 2.5 GB, Apache 2.0 licence
ollama create civiclens -f deploy/ollama/Modelfile
```

Add this to `.env` in the project folder, then restart the workers:

```
OPENAI_BASE_URL=http://localhost:11434/v1
OPENAI_API_KEY=ollama
OPENAI_MODEL=civiclens
OPENAI_REASONING_EFFORT=none
OPENAI_INPUT_PRICE=0
OPENAI_OUTPUT_PRICE=0
OPENAI_CONTEXT_TOKENS=6144
OPENAI_TIMEOUT=1800
OPENAI_CALL_DEADLINE_SECONDS=1860
ANALYSIS_LEASE_SECONDS=1980
ANALYSIS_MAX_SECONDS=43200
ANALYSIS_CHUNK_SIZE=6000
ANALYSIS_CHUNK_OVERLAP=200
ANALYSIS_MAX_ITEMS_PER_CHUNK=3
ANALYSIS_MAX_OUTPUT_TOKENS=1000
QUESTION_MAX_PASSAGES=3
```

If the workers run in Docker, use `http://host.docker.internal:11434/v1` instead of `localhost`. The key can be any text.

## What to expect

Measured on a laptop with 8 GB of memory, a Core i5-10300H and no usable graphics card, with other programs open:

| Task | Time |
|---|---|
| A question about three very short notices | about 50 seconds |
| Analysis of a 50-word circular | 5 minutes |
| Analysis of a 35-page report | about 9 minutes for each of 17 parts, so roughly 3 hours (estimated from one part) |

The answers about the short notices were correct. On the report, the model quoted less exactly: 1 of 3 findings and 2 of 3 figures in the measured part passed the evidence check, and CivicLens dropped the rest.

- **Memory decides the speed.** The model needs about 3.6 GB. When Windows runs out it uses the disk, and a part can take many times longer. Close browsers and editors.
- **A graphics card helps most.** `ollama ps` shows `100% CPU` when none is used.
- The settings above ask for only three findings, entities and figures per part, because writing is the slow step. Remove `ANALYSIS_MAX_ITEMS_PER_CHUNK` for full results on a faster computer.
- Finished parts are saved. After a stop or a failure, run the analysis again to continue.
- Ollama cuts input that does not fit its context **without an error**. `OPENAI_CONTEXT_TOKENS` makes CivicLens refuse such input instead. Keep it equal to `num_ctx` in the Modelfile.
- `qwen3:1.7b` needs less memory, but in one test CivicLens had to drop all of its findings.

## A free online service

For documents that are **already public**, Google's Gemini has a free tier with daily limits. Google [uses free-tier content to improve its products](https://aistudio.google.com/docs/pricing), so never send confidential documents. Replace the block above with this and your own key from [AI Studio](https://aistudio.google.com/apikey):

```
OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
OPENAI_API_KEY=your-gemini-key
OPENAI_MODEL=gemini-3.5-flash-lite
OPENAI_REASONING_EFFORT=low
OPENAI_INPUT_PRICE=0
OPENAI_OUTPUT_PRICE=0
OPENAI_TIMEOUT=120
OPENAI_CALL_DEADLINE_SECONDS=180
ANALYSIS_CHUNK_SIZE=8000
ANALYSIS_MAX_OUTPUT_TOKENS=8192
```

Its thinking cannot be switched off and uses part of the output limit, which is therefore higher. This follows Google's documentation but has not been tested with CivicLens. If the free limit interrupts an analysis, run it again later: it continues where it stopped.

## Other services

Set `OPENAI_BASE_URL`, `OPENAI_API_KEY` and `OPENAI_MODEL` for any other compatible service. Document text is sent there. The privacy policy, the FAQ and the Ask page name OpenAI, so change them if other people use your server.
