# DropTrace

**An AI agent that finds out why a business metric dropped, what it cost, and who should fix it.**

Revenue is down 17%. Is it a holiday, a broken checkout, an empty shelf, or just broken tracking? DropTrace checks the data, reads the company change log, names the cause, estimates the money lost and waits for a person to approve the next step.

![Dashboard showing an Android checkout failure and its cost](docs/dashboard.png)

## Results

Scored on 80 held-out incidents after the design was frozen. "Fully right" means the cause, the segment and the exact change note are all correct, or it correctly says no note exists.

| System | Cause and segment | Fully right | 95% interval | Tokens per incident |
| --- | --- | --- | --- | --- |
| Statistics + embeddings, no LLM | 99% | 51.2% | 40% to 62% | 0 |
| DropTrace v1, one direct question to a local 2B model | 99% | 65.0% | 54% to 74% | 458 |
| DropTrace v2, local 2B model | 99% | 71.3% | 60% to 80% | 2,361 |
| DropTrace v2, local 4B model tags notes | 99% | 82.5% | 73% to 89% | 2,184 |
| **DropTrace v2, Gemini 3.5 Flash-Lite** | 99% | **93.8%** | 86% to 97% | 2,093 |

![Accuracy of every system on the same 40 incidents](docs/results.png)

- **Gemini never lost to the no-LLM version** on a single incident: 34 wins, 0 losses (McNemar p < 0.001). Against the local 4B setup it was 9 wins, 0 losses (p = 0.004).
- **Failures no rule was written for:** cause and segment right on 24 of 24. Fully right on 21 of 24 with Gemini and 14 of 24 with local models. The statistics flag them and the agent confirms what they are.
- **Site-wide outages:** found on 24 of 24 held-out cases. Fully right on 20 of 24 with Gemini, 7 of 24 with local models and 4 of 24 with no LLM. This check was added after the main test, tuned on separate cases, and changes none of the results above.
- **Dollar estimates** had a median error of 10% on the 50 incidents that lost money.
- **Prompt injection:** 0 of 48 attempts worked on DropTrace (24 with local models, 24 with Gemini). The free-roaming agent followed 2 of 48.
- **The five Gemini mistakes:** three real notes missed, one wrong change blamed, one false alarm on a quiet day.

### Does the structure still help with a strong model?

Yes. This gives Gemini every tool and lets it run the whole investigation, against DropTrace with the same model on the same 40 incidents.

| Same model, same 40 incidents | Fully right | 95% interval | Tokens per incident |
| --- | --- | --- | --- |
| Free-roaming Gemini agent | 23 of 40 | 42% to 72% | 13,262 |
| **DropTrace with Gemini** | **37 of 40** | 80% to 97% | **2,162** |

DropTrace alone was right on 15 and the agent alone on 1 (McNemar p < 0.001), with 84% fewer tokens. DropTrace with small local models also got 32 of 40 on the same incidents. With a local 2B model the free-roaming agent was fully right on 2 of 40, and an SQL-only agent on 0 of 40.

## How it works

```mermaid
flowchart TD
    A[Alert] --> B[Statistics check<br/>difference-in-differences]
    B -->|clear case| E[Change note reader<br/>LLM tags, code matches]
    B -->|something is odd| C[Investigator agent<br/>LLM with 6 tools]
    C --> D[Verifier<br/>code tests the claim]
    D -->|fails once| C
    D --> E
    E --> F[Dollar estimate and report]
    F --> G{Person approves?}
    G -->|yes| H[Ticket]
    G -->|no| I[Closed]
```

- **Code does the maths, the model does the reading.** Every number in a report comes from SQL or Python.
- **Each segment is compared with its peers over the same days**, so holidays and weekends cancel out.
- **The verifier can reject an answer**, including one that is true but too wide, such as "card is down" when only card on Android is.
- **"Not documented" is a valid answer.** The model tags change notes without seeing the incident, so it cannot be led into blaming one.
- **Nothing happens without a yes.** Runs pause, survive a restart and resume after a decision.

## The benchmark

20.7M real events from an online cosmetics store (REES46, October 2019 to February 2020) form the base. I plant incidents in real 35-day slices, so the cause, segment, date and dollar loss are known exactly.

| Real | Simulated |
| --- | --- |
| Visits, carts, purchases, prices, dates, category groups, seasonality | Device, channel, region, payment method, checkout starts, department names, incidents, change log |

Notes are indirect ("Klarna contract renewal"), innocent changes ship on the same days, about a quarter of causes are never documented, and one test set holds failure types no rule was written for.

## Run it

```bash
pip install -e ".[dashboard,dev]"
droptrace build                      # downloads about 450 MB and builds everything
cp .env.example .env                 # point it at a local model or a free hosted one
droptrace investigate test-001
streamlit run src/droptrace/dashboard.py
```

Any OpenAI-compatible endpoint should work, such as llama.cpp, Ollama, Groq or Gemini. Run `droptrace check-model` to confirm yours does.

**With Docker:** run `droptrace build` once, fill in `.env`, then `docker compose up --build`. The dashboard is on port 8501 and the API on 8000.

**With a hosted model on GitHub:** add a repository secret called `LLM_API_KEY`, then start the `hosted-eval` workflow from the Actions tab.

| Command | What it does |
| --- | --- |
| `droptrace evaluate --system droptrace --split test` | Score a system on the benchmark |
| `droptrace evaluate --system rules_only --split test` | Score the version without any LLM |
| `droptrace mcp --incident test-001` | Serve the tools over MCP |
| `uvicorn droptrace.api:app` | Start the HTTP API |
| `python scripts/report.py` | Rebuild the results summary and chart |
| `pytest` | Run the tests on a small made-up warehouse, no download or model needed |

## Code map

| Path | Role |
| --- | --- |
| `data/build.py`, `data/incidents.py` | Warehouse and benchmark |
| `stats.py`, `signatures.py` | Difference-in-differences and incident checks |
| `agent/graph.py` | LangGraph state machine |
| `agent/tagger.py` | Change note reader |
| `tools.py`, `sqlguard.py`, `mcp_server.py` | Tools, SQL guard and MCP server |
| `evaluate.py`, `redteam.py` | Scoring and prompt injection tests |

Every graded answer, right or wrong, is in [`results/raw`](results/raw).

## Limits

- Incidents are planted, and each has one main cause. Real ones can overlap.
- The site-wide check looks at failed payments. If visitors simply stop arriving from everywhere at once, it can still be mistaken for a quiet period. It also ignores drops in payment success under 20%.
- I wrote both the incidents and the rules, so the high cause accuracy shows the method works on known failure types. The unseen set is the harder check.
- Test incidents are new, but they share a pool of note wording with an earlier test set I had looked at.
- Latency was measured on a 2-core CPU, and one hosted model has been tested so far.

## Data and licence

Code is MIT. Event data comes from the [REES46 marketplace dataset](https://rees46.com/en/datasets) and is downloaded, not redistributed.
