# Architecture

```
Claude / Cursor / Inspector ──MCP──┐
                                   ├─> /mcp (8 typed tools) ──┐
Browser ──SSE──> /api/chat (Genie) ┘                          ├─> commerce.py ─> Postgres
Browser / REST clients ──> /api/*  ───────────────────────────┘      │
                                                                safety.py
```

One FastAPI process serves the REST API, the MCP server and the web page.

| File | Job |
|---|---|
| `app/safety.py` | Allergen and diet rules, pure functions |
| `app/commerce.py` | Search, ETA, cart, confirmation, orders, simulator |
| `app/mcp_server.py` | Typed MCP tools, bearer auth |
| `app/agent.py` | Genie's tool loop, confirmation gate |
| `app/db.py`, `app/auth.py` | Schema, seed, passwords, tokens |

## Data model

```
restaurants 1 --- * dishes
users 1 --- * cart_items * --- 1 dishes
users 1 --- * confirmations
users 1 --- * orders * --- 1 restaurants
```

| Table | Main columns |
|---|---|
| `restaurants` | id, name, city, cuisine, lat, lng, rating, open_hours, is_open |
| `dishes` | id, restaurant_id, name, veg_type, jain_friendly, spice_level, allergens, price, prep_minutes |
| `users` | id, email, password_hash, address, city, lat, lng, diet, allergens, budget |
| `cart_items` | user_id, dish_id, quantity |
| `confirmations` | id, user_id, cart_hash, total, max_total, expires_at, used |
| `orders` | id, user_id, restaurant_id, items (snapshot), total, eta_minutes, placed_at, cancelled |

## Trade-offs

| Choice | Gain | Cost |
|---|---|---|
| One FastAPI service | Simple to deploy and follow | Parts cannot scale separately |
| Own agent loop, no framework | Confirmation gate is fully visible | Retries and history handled by hand |
| Order status derived from time | No background worker, survives restarts | Not event driven |
| Chat memory in process | No extra infrastructure | One worker; a restart clears chats |
| Search filters in Python | Safety rules live in one function | Slow for a large catalogue |
| Straight-line ETA at 25 km/h | No maps API | Ignores roads and traffic |
| Small free-tier model | Fast and cheap | Weaker reasoning; free limits |

## Why the rules are in code

A prompt is a request; a model can ignore it or be talked out of it. Every entry point calls
`commerce.py`, so an outside assistant gets the same rules as Genie.

- **Allergen and diet:** checked in search, on add to cart, at preview and again at placement.
- **Confirmation id:** random, stored server-side, tied to one user and a hash of the cart, expires in
  10 minutes, single use (atomic update).
- **Above ₹2,000 or above budget:** `place_order` also needs `user_reconfirmed=true`.
- **Stated limit:** `preview_order(max_total=...)` refuses a cart over it. Genie reads "under ₹N" from the
  user's text in code and sets it, so the model cannot drop it. An outside MCP client must pass it itself.
- **Prompt injection:** restaurant descriptions are never returned by any tool, so the model never reads
  them. No tool can change the delivery address.

## What code cannot guarantee

Over MCP, the server cannot see the human. An outside assistant could call `preview_order` and
`place_order` back to back, or set `user_reconfirmed` itself. Genie closes this gap: the model is not
given `place_order`, and code calls it only when the message after a preview is a clear yes.

## Ask or act

The model asks one question when the request has no usable target ("something nice", "make it two"
with an empty cart) and otherwise acts, since the preview gives the user a chance to correct it.
This part is prompt-driven and is measured by the evals.
