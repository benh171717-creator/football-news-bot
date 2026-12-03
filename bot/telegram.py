"""עיצוב ושליחת הודעות לטלגרם."""
import html
import os

import requests

TIER_TAG = {1: "🔴 חשוב", 2: "🟡 בינוני", 3: "⚪ שולי"}
CATEGORY = {
    "transfer": "🚨 העברה",
    "injury": "🏥 פציעה",
    "result": "⚽ תוצאה",
    "lineup": "📋 הרכב",
    "coach": "👔 מאמן",
    "quote": "💬 ציטוט",
    "official": "📢 רשמי",
    "other": "⚽ חדשות",
}


CERTAINTY = {"official": " · ✅ רשמי", "reported": " · 🗞 דיווח", "rumor": " · ❓ שמועה"}


def format_message(item, res, team_name):
    e = html.escape
    tier = res["tier"]
    tag = CERTAINTY.get(res.get("certainty"), "")
    lines = [
        f"{TIER_TAG[tier]} · {CATEGORY.get(res.get('category'), CATEGORY['other'])} · {e(team_name)}{tag}",
        "",
        f"<b>{e(res['title'].strip())}</b>",
        "",
        e(res["summary"].strip()),
        "",
    ]
    credit = f"📰 לפי {e(item['source'])}"
    cited = (res.get("cited_source") or "").strip()
    if cited and cited.lower() != item["source"].lower():
        credit += f" (מצטט את {e(cited)})"
    lines.append(f"{credit} · <a href=\"{e(item['url'], quote=True)}\">לכתבה המלאה</a>")
    if res.get("partial"):
        lines.append("🔒 סיכום חלקי - הכתבה המלאה לא הייתה נגישה")
    return "\n".join(lines)


def send(text, silent=False):
    token, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    r = requests.post(
        f"                            {token}/sendMessage",
        json={
            "chat_id": chat,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "disable_notification": silent,
        },
        timeout=30,
    )
    if not r.ok:
        raise RuntimeError(f"telegram {r.status_code}: {r.text[:200]}")
