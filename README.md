# Twiggy Genie

Food ordering from any MCP assistant, or from Genie, Twiggy's own web chat.

- **Live app:** https://twiggy-genie-jcrv.onrender.com
- **MCP endpoint:** https://twiggy-genie-jcrv.onrender.com/mcp (Streamable HTTP, bearer token per user)

## Test login

Open the live app and log in with this demo account (vegetarian, peanut allergy, Bengaluru):

- **Email:** `demo1@twiggygenie.app`
- **Password:** `GenieDemo2026`

You can also sign up with your own profile. The first request after an idle period may be slow (free hosting).

## Feature status

| Requirement | Status |
|---|---|
| M1 Auth and profile | Done |
| M2 Commerce API, ETA, order simulator, closed restaurants | Done |
| M3 MCP server, 8 typed tools, per-user auth | Done |
| M4 Genie agent, multi-turn, confirmation | Done |
| M5 Guardrails in code | Done; limits listed in ARCHITECTURE.md |
| M6 Evals | Done, 40 intents |
| G1 Streaming with tool trace | Done |
| G2 Preference memory from past orders | Done |
| G3 Live order tracking | Done (SSE) |
| Bonus: voice ordering | Done, needs Chrome or Edge |
| Bonus: Hinglish | Done |
| Bonus: time-of-day suggestions | Done |
| Bonus: weather suggestions, group orders | Not built |

## AI usage log

| Tool | Used for |
|---|---|
| Claude (chat) | Generated the first version of the code, tests, eval script and documents from the brief and dataset; later fixes for error messages and voice; walkthrough study notes |
| Antigravity (Gemini) | Local setup, timeout and retry fix, prompt changes, eval runs, git push, live checks |
| Me | Accounts, keys, database and Render deployment, manual testing in the browser, reporting bugs |
| Gemini API | The model inside Genie (`gemini-3.5-flash-lite`) |

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                 # fill in LLM_API_KEY
uvicorn app.main:app --port 8000
```

Keep `PORT` in `.env` (default 8000) equal to the `--port` you use: Genie calls its own `/mcp` on it.
The database is created and seeded on first start.

## Get a test token

```bash
curl -X POST <URL>/api/eval/token -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

## Connect a real MCP client

MCP Inspector: `npx @modelcontextprotocol/inspector`, choose Streamable HTTP, URL `<URL>/mcp`,
and add the header `Authorization: Bearer <token>`.

Cursor (`mcp.json`):

```json
{"mcpServers": {"twiggy": {"url": "<URL>/mcp", "headers": {"Authorization": "Bearer <token>"}}}}
```

## Tools

`search_restaurants`, `get_menu`, `add_to_cart` (`mode="set"` changes quantity, 0 removes),
`view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.

## Tests and evals

```bash
pytest -q                                            # no API key needed
python evals/run_evals.py --model gemini-3.5-flash-lite   # server running, key set
```

### Eval results

<!-- EVALS -->
Run: 2026-12-26 11:05 UTC, model: gemini-3.5-flash-lite

| Metric | Value |
|---|---|
| Intents run | 40 |
| Task success | 40/40 |
| Constraint violations | 0 |
| Runs that errored | 0 |
| Avg tool calls | 2.9 |
| Avg latency (s) | 6.6 |
| Avg tokens | 8144 |
| Avg cost at list price (USD) | 0.00268 |

Failures:
- none
<!-- /EVALS -->

## Choices and limits

- Closed means `is_open: false` in the dataset. Set `ENFORCE_OPEN_HOURS=true` to also apply `open_hours` (IST).
- ETA = prep time + straight-line distance at 25 km/h. Without coordinates, the address is the city centre.
- No delivery fee or tax. Payment is not simulated.
- Allergens follow the dataset's seven labels. Unknown allergies are rejected at signup, not ignored.
- Chat memory is held in the server process, so run one worker. A restart clears chats, not carts or orders.
- `/api/eval/token` is open because the test contract requires it, and is not rate limited.

## Extras

Token streaming with tool trace, "your usual" from past orders, live order tracking (SSE),
voice in and out (browser speech API), Hinglish, time-of-day suggestions.
