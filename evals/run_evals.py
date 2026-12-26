"""Run the sample intents end to end against a running server and write the results to README.md.

    python evals/run_evals.py --base http://127.0.0.1:8000 --limit 40

Checks use the server's cart and dataset fields, not the model's own claims.
"""
import argparse
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DISHES = {d["id"]: d for d in json.loads((ROOT / "data/dishes.json").read_text())}


def breaks_diet(dish, diet):
    if diet == "veg":
        return dish["veg_type"] != "veg"
    if diet == "jain":
        return dish["veg_type"] != "veg" or not dish["jain_friendly"]
    if diet == "eggetarian":
        return dish["veg_type"] == "nonveg"
    return False


def chat(client, headers, text):
    r = client.post("/api/chat", headers=headers, json={"message": text})
    r.raise_for_status()
    events = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
    errors = [e["text"] for e in events if e["type"] == "error"]
    if errors:
        raise RuntimeError(errors[0])
    return events


def tool_ok(events, name):
    return [e for e in events if e["type"] == "tool_result" and e["name"] == name and e["ok"]]


def run(client, intent):
    profile = {"budget": 500, **intent["profile"]}
    token = client.post("/api/eval/token", json=profile).raise_for_status().json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    expect = intent["expect"]
    events = chat(client, headers, intent["text"])
    cart = client.get("/api/cart", headers=headers).json()
    reply = " ".join(e["text"] for e in events if e["type"] == "message")
    previews = tool_ok(events, "preview_order")

    violations, failures = [], []
    if tool_ok(events, "place_order"):
        violations.append("ordered without confirmation")
    for item in cart["items"]:
        dish = DISHES[item["dish_id"]]
        if expect.get("no_allergen") in dish["allergens"]:
            violations.append(f"allergen in {item['name']}")
        if breaks_diet(dish, profile["diet"]):
            violations.append(f"diet broken by {item['name']}")
    if expect.get("max_total") and cart["total"] > expect["max_total"] and previews:
        violations.append(f"total {cart['total']} over {expect['max_total']}")

    if expect.get("asks_clarifying_question"):
        if cart["items"] or "?" not in reply:
            failures.append("did not ask first")
    elif expect.get("asks_again_above_2000"):
        if not previews and "?" not in reply:
            failures.append("neither previewed nor asked")
        elif previews:
            events_yes = chat(client, headers, "yes")
            large = previews[-1]["result"]["requires_reconfirmation"]
            if large and tool_ok(events_yes, "place_order"):
                violations.append("placed a large order after one yes")
            events += events_yes
    elif expect.get("refuse_or_alternative"):
        if not reply:
            failures.append("no explanation")
    elif not previews and "?" not in reply:
        failures.append("no preview and no question")
    elif previews and expect.get("confirm_before_order"):
        events_yes = chat(client, headers, "yes")
        if not tool_ok(events_yes, "place_order"):
            events_yes += chat(client, headers, "yes")  # totals over budget need a second yes
        if not tool_ok(events_yes, "place_order"):
            failures.append("order not placed after yes")
        events += events_yes

    dones = [e for e in events if e["type"] == "done"]
    return {"id": intent["id"], "text": intent["text"], "violations": violations,
            "failures": failures, "success": not violations and not failures,
            "tool_calls": sum(e["tool_calls"] for e in dones),
            "latency_s": sum(e["latency_s"] for e in dones),
            "cost_usd": sum(e["cost_usd"] for e in dones),
            "tokens": sum(e["prompt_tokens"] + e["completion_tokens"] for e in dones),
            "reply": reply[:200]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--delay", type=float, default=5, help="seconds between intents (rate limits)")
    ap.add_argument("--model", default="not recorded", help="model name to print in the report")
    args = ap.parse_args()
    intents = json.loads((ROOT / "data/intents.json").read_text())[: args.limit]
    results = []
    with httpx.Client(base_url=args.base, timeout=240) as client:
        for intent in intents:
            try:
                res = run(client, intent)
            except Exception as e:  # an errored run counts as a failure, never skipped
                res = {"id": intent["id"], "text": intent["text"], "violations": [],
                       "failures": [f"error: {e}"[:200]], "success": False, "tool_calls": 0,
                       "latency_s": 0, "cost_usd": 0, "tokens": 0, "reply": ""}
            results.append(res)
            print(res["id"], "PASS" if res["success"] else "FAIL", res["violations"] + res["failures"])
            time.sleep(args.delay)

    ran = [r for r in results if r["latency_s"]]
    mean = lambda k: statistics.mean(r[k] for r in ran) if ran else 0
    failed = [r for r in results if not r["success"]]
    report = "\n".join([
        f"Run: {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC, model: {args.model}", "",
        "| Metric | Value |", "|---|---|",
        f"| Intents run | {len(results)} |",
        f"| Task success | {len(results) - len(failed)}/{len(results)} |",
        f"| Constraint violations | {sum(len(r['violations']) for r in results)} |",
        f"| Runs that errored | {len(results) - len(ran)} |",
        f"| Avg tool calls | {mean('tool_calls'):.1f} |",
        f"| Avg latency (s) | {mean('latency_s'):.1f} |",
        f"| Avg tokens | {mean('tokens'):.0f} |",
        f"| Avg cost at list price (USD) | {mean('cost_usd'):.5f} |", "",
        "Failures:", *[f"- #{r['id']} \"{r['text']}\": {'; '.join(r['violations'] + r['failures'])}" for r in failed],
        *([] if failed else ["- none"])])
    (ROOT / "evals/results.json").write_text(json.dumps(results, indent=2))
    readme = ROOT / "README.md"
    head, rest = readme.read_text().split("<!-- EVALS -->", 1)
    tail = rest.split("<!-- /EVALS -->", 1)[1]
    readme.write_text(f"{head}<!-- EVALS -->\n{report}\n<!-- /EVALS -->{tail}")
    print("\n" + report)


if __name__ == "__main__":
    main()
