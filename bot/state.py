"""הזיכרון של הבוט: מה כבר נראה, מה נשלח, וכמה קריאות למודל נעשו היום. נשמר ב-state.json בריפו."""
import json
import os
import time

SEEN_TTL = 7 * 86400
SENT_TTL = 48 * 3600


def load(path):
    if not os.path.exists(path):
        return {"bootstrapped": False, "seen": {}, "sent": [], "day": "", "summaries": 0, "triages": 0, "last_triage": 0}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(state, path):
    now = time.time()
    state["seen"] = {k: v for k, v in state["seen"].items() if now - v < SEEN_TTL}
    state["sent"] = [s for s in state["sent"] if now - s["ts"] < SENT_TTL]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=0)


def roll_day(state):
    today = time.strftime("%Y-%m-%d", time.gmtime())
    if state.get("day") != today:
        state["day"], state["summaries"], state["triages"] = today, 0, 0


def mark_seen(state, item):
    state["seen"][item["id"]] = time.time()


def record_sent(state, item, res, message=""):
    state["sent"].append(
        {"ts": time.time(), "title": res["title"], "orig": item["title"], "team": res.get("team"), "url": item["url"],
         "summary": res.get("summary", ""), "message": message}
    )
