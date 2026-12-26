# Twiggy Genie

Food ordering from any MCP assistant, or from Genie, Twiggy's own web chat.

- **Live app:** https://twiggy-genie-jcrv.onrender.com
- **MCP endpoint:** https://twiggy-genie-jcrv.onrender.com/mcp (Streamable HTTP, bearer token per user)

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
python evals/run_evals.py --model gemini-3.8-flash   # server running, key set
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
