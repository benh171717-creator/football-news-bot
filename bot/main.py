"""ריצה אחת של הבוט: איסוף -> סינון -> מיון כותרות -> סיכום -> שליחה. מופעל כל 5 דקות."""
import json
import os
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import fetch, filters, llm, state as st, telegram

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_PATH = os.environ.get("STATE_PATH", os.path.join(ROOT, "state.json"))

# המכסות נגזרות מהשכבה החינמית של Groq (כ-200 אלף טוקנים ביום). אפשר לשנות דרך משתני סביבה.
DAILY_SUMMARIES = int(os.environ.get("DAILY_SUMMARIES", "70"))
DAILY_TRIAGES = int(os.environ.get("DAILY_TRIAGES", "70"))
SUMMARIES_PER_RUN = int(os.environ.get("SUMMARIES_PER_RUN", "5"))
TRIAGE_INTERVAL = int(os.environ.get("TRIAGE_INTERVAL", "900"))  # מיון כותרות לכל היותר פעם ב-15 דקות
TRIAGE_BATCH = 40
MAX_AGE = 12 * 3600          # ידיעה ישנה מזה לא נשלחת
PAUSE = int(os.environ.get("LLM_PAUSE", "20"))  # מגבלת טוקנים לדקה
MIN_ARTICLE_CHARS = 400  # כתבה בלי מספיק טקסט (חומת תשלום, דף וידאו) לא נשלחת - רק כתבות עם תוכן של ממש


def is_stale(date_str, now=None):
    """כתבה שתאריך הפרסום שלה לפני היום (שעון ישראל) נחשבת ישנה. אחרי חצות סולחים על אתמול עד 02:00."""
    if not date_str:
        return False
    now = now or datetime.now(ZoneInfo("Asia/Jerusalem"))
    today = now.date()
    try:
        d = datetime.strptime(date_str[:10], "%Y-%m-%d").date()
    except ValueError:
        return False
    if d >= today:
        return False
    return not (d == today - timedelta(days=1) and now.hour < 2)


NON_FOOTBALL_URL = ("basketball", "/basket", "/nba", "euroleague", "/tennis", "volleyball", "handball")


def is_non_football_url(url):
    """באתרים רבים הענף מופיע בכתובת (למשל sport1.../israeli-basketball/...)."""
    u = url.lower()
    return any(k in u for k in NON_FOOTBALL_URL)


def interleave_by_source(items):
    """מסדר את התור לסירוגין בין מקורות (החדש ביותר מכל מקור קודם), כדי שאתר אחד לא ישתלט על כל הסבבים."""
    groups = {}
    for it in sorted(items, key=lambda x: -x["ts"]):
        groups.setdefault(it["source"], []).append(it)
    out, lists = [], list(groups.values())
    while any(lists):
        for lst in lists:
            if lst:
                out.append(lst.pop(0))
    return out


def load_cfg(name):
    with open(os.path.join(ROOT, "config", name), encoding="utf-8") as f:
        return json.load(f)


def run(log=print, deps=None):
    d = {"fetch_all": fetch.fetch_all, "article": fetch.fetch_article_text, "triage": llm.triage,
         "summarize": llm.summarize, "send": telegram.send, "pause": llm.pause}
    d.update(deps or {})

    teams_cfg, sources = load_cfg("teams.json"), load_cfg("sources.json")["sources"]
    teams = teams_cfg["teams"]
    by_key = {t["key"]: t for t in teams}
    state = st.load(STATE_PATH)
    st.roll_day(state)

    items, errors = d["fetch_all"](sources, log)
    log(f"[run] fetched {len(items)} items, {len(errors)} source errors")

    # ריצה ראשונה: לא מציפים בכל מה שכבר באתרים, רק מסמנים ומודיעים שהבוט חי
    if not state["bootstrapped"]:
        for it in items:
            st.mark_seen(state, it)
        state["bootstrapped"] = True
        total = sum(1 for s in sources if s.get("enabled", True))
        d["send"](f"✅ הבוט פעיל. {total - len(errors)} מקורות עובדים, {len(errors)} נכשלו.\n"
                  "מעכשיו יישלחו רק ידיעות חדשות.")
        st.save(state, STATE_PATH)
        return

    now = time.time()
    new, ids = [], set()
    for it in items:
        if it["id"] in state["seen"] or it["id"] in ids:
            continue
        ids.add(it["id"])
        if now - it["ts"] > MAX_AGE:
            st.mark_seen(state, it)
            continue
        new.append(it)

    for it in new:
        if is_non_football_url(it["url"]):
            st.mark_seen(state, it)
    new = [it for it in new if not is_non_football_url(it["url"])]

    candidates = filters.prefilter(new, teams_cfg, log)
    kept = {c["id"] for c in candidates}
    for it in new:
        if it["id"] not in kept:
            st.mark_seen(state, it)  # נפסל בסינון הזול - לא בודקים שוב

    # כפילות לפי כותרת מול מה שכבר נשלח ומול פריטים אחרים באותה ריצה
    recent_titles = [s["orig"] for s in state["sent"]]
    unique = []
    for it in sorted(candidates, key=lambda x: -x["ts"]):
        if filters.is_near_duplicate(it["title"], recent_titles + [u["title"] for u in unique]):
            st.mark_seen(state, it)
            continue
        unique.append(it)

    # שם קבוצה בכותרת -> ישר לסיכום. בלי שם קבוצה (אתרים ישראליים כלליים) -> מיון כותרות קודם
    direct = [it for it in unique if it["matched"]]
    unsure = [it for it in unique if not it["matched"]]
    log(f"[run] new={len(new)} direct={len(direct)} unsure={len(unsure)}")

    sent_count, called = 0, False
    try:
        queue = list(direct)
        if unsure and now - state.get("last_triage", 0) >= TRIAGE_INTERVAL and state["triages"] < DAILY_TRIAGES:
            batch = unsure[:TRIAGE_BATCH]
            state["last_triage"] = now
            try:
                verdicts = d["triage"](batch, teams, state["sent"][-20:], log)
                state["triages"] += 1
            except llm.LLMUnavailable as e:
                verdicts = []  # מיון נכשל - לא עוצרים את הסיכומים של ידיעות עם שם קבוצה בכותרת
                log(f"[run] triage failed, continuing with direct items: {e}")
            called = True
            for it, v in zip(batch, verdicts):
                if not v.get("keep", True) or v.get("dup"):
                    st.mark_seen(state, it)
                    continue
                if v.get("team") in by_key:
                    it["matched"] = [v["team"]]
                queue.append(it)
        # מה שלא נכנס לריצה הזו נשאר "לא נראה" ויטופל בריצה הבאה

        for it in interleave_by_source(queue)[:SUMMARIES_PER_RUN]:
            if state["summaries"] >= DAILY_SUMMARIES:
                raise llm.LLMUnavailable("daily summary cap reached")
            if called:
                d["pause"](PAUSE)
            if not it.get("text"):
                got = d["article"](it["url"])
                it["text"], pub = got if isinstance(got, tuple) else (got, None)
                if is_stale(pub):
                    st.mark_seen(state, it)  # ידיעה ישנה שהופיעה שוב בעמוד הבית - לא שולחים ולא מבזבזים מכסה
                    log(f"[run] skip stale ({pub}): {it['title'][:60]}")
                    continue
            if len(it.get("text") or "") < MIN_ARTICLE_CHARS:
                st.mark_seen(state, it)
                log(f"[run] skip thin article: {it['title'][:60]}")
                continue
            res = d["summarize"](it, teams, state["sent"][-15:], log)
            called = True
            state["summaries"] += 1
            st.mark_seen(state, it)

            team = by_key.get(res.get("team"))
            tier = res.get("tier")
            if res.get("sport", "football") != "football":
                continue  # כדורסל וענפים אחרים לא נשלחים, גם אם שם המועדון זהה
            if not res.get("relevant") or res.get("dup") or team is None or tier not in (1, 2, 3):
                continue  # סינון קשיח: קבוצה שלא ברשימה הסגורה לא נשלחת
            if tier > team["max_tier"]:
                continue  # למשל מארסיי/מונאקו: רק "חשוב"
            if res.get("partial") or not (res.get("title") and res.get("summary")):
                continue
            d["send"](telegram.format_message(it, res, team["name"]), silent=(tier == 3))
            st.record_sent(state, it, res)
            sent_count += 1
    except llm.LLMUnavailable as e:
        log(f"[run] model unavailable, remaining items wait for next run: {e}")
    finally:
        st.save(state, STATE_PATH)
    log(f"[run] sent={sent_count} summaries_today={state['summaries']}/{DAILY_SUMMARIES} "
        f"triages_today={state['triages']}/{DAILY_TRIAGES}")


if __name__ == "__main__":
    sys.exit(run())
"""ריצה אחת של הבוט: איסוף -> סינון -> מיון כותרות -> סיכום -> שליחה. מופעל כל 5 דקות."""
import json
import os
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import fetch, filters, llm, state as st, telegram

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_PATH = os.environ.get("STATE_PATH", os.path.join(ROOT, "state.json"))

# המכסות נגזרות מהשכבה החינמית של Groq (כ-200 אלף טוקנים ביום). אפשר לשנות דרך משתני סביבה.
DAILY_SUMMARIES = int(os.environ.get("DAILY_SUMMARIES", "70"))
DAILY_TRIAGES = int(os.environ.get("DAILY_TRIAGES", "70"))
SUMMARIES_PER_RUN = int(os.environ.get("SUMMARIES_PER_RUN", "5"))
TRIAGE_INTERVAL = int(os.environ.get("TRIAGE_INTERVAL", "900"))  # מיון כותרות לכל היותר פעם ב-15 דקות
TRIAGE_BATCH = 40
MAX_AGE = 12 * 3600          # ידיעה ישנה מזה לא נשלחת
PAUSE = int(os.environ.get("LLM_PAUSE", "20"))  # מגבלת טוקנים לדקה


def is_stale(date_str, now=None):
    """כתבה שתאריך הפרסום שלה לפני היום (שעון ישראל) נחשבת ישנה. אחרי חצות סולחים על אתמול עד 02:00."""
    if not date_str:
        return False
    now = now or datetime.now(ZoneInfo("Asia/Jerusalem"))
    today = now.date()
    try:
        d = datetime.strptime(date_str[:10], "%Y-%m-%d").date()
    except ValueError:
        return False
    if d >= today:
        return False
    return not (d == today - timedelta(days=1) and now.hour < 2)


NON_FOOTBALL_URL = ("basketball", "/basket", "/nba", "euroleague", "/tennis", "volleyball", "handball")


def is_non_football_url(url):
    """באתרים רבים הענף מופיע בכתובת (למשל sport1.../israeli-basketball/...)."""
    u = url.lower()
    return any(k in u for k in NON_FOOTBALL_URL)


def interleave_by_source(items):
    """מסדר את התור לסירוגין בין מקורות (החדש ביותר מכל מקור קודם), כדי שאתר אחד לא ישתלט על כל הסבבים."""
    groups = {}
    for it in sorted(items, key=lambda x: -x["ts"]):
        groups.setdefault(it["source"], []).append(it)
    out, lists = [], list(groups.values())
    while any(lists):
        for lst in lists:
            if lst:
                out.append(lst.pop(0))
    return out


def load_cfg(name):
    with open(os.path.join(ROOT, "config", name), encoding="utf-8") as f:
        return json.load(f)


def run(log=print, deps=None):
    d = {"fetch_all": fetch.fetch_all, "article": fetch.fetch_article_text, "triage": llm.triage,
         "summarize": llm.summarize, "send": telegram.send, "pause": llm.pause}
    d.update(deps or {})

    teams_cfg, sources = load_cfg("teams.json"), load_cfg("sources.json")["sources"]
    teams = teams_cfg["teams"]
    by_key = {t["key"]: t for t in teams}
    state = st.load(STATE_PATH)
    st.roll_day(state)

    items, errors = d["fetch_all"](sources, log)
    log(f"[run] fetched {len(items)} items, {len(errors)} source errors")

    # ריצה ראשונה: לא מציפים בכל מה שכבר באתרים, רק מסמנים ומודיעים שהבוט חי
    if not state["bootstrapped"]:
        for it in items:
            st.mark_seen(state, it)
        state["bootstrapped"] = True
        total = sum(1 for s in sources if s.get("enabled", True))
        d["send"](f"✅ הבוט פעיל. {total - len(errors)} מקורות עובדים, {len(errors)} נכשלו.\n"
                  "מעכשיו יישלחו רק ידיעות חדשות.")
        st.save(state, STATE_PATH)
        return

    now = time.time()
    new, ids = [], set()
    for it in items:
        if it["id"] in state["seen"] or it["id"] in ids:
            continue
        ids.add(it["id"])
        if now - it["ts"] > MAX_AGE:
            st.mark_seen(state, it)
            continue
        new.append(it)

    for it in new:
        if is_non_football_url(it["url"]):
            st.mark_seen(state, it)
    new = [it for it in new if not is_non_football_url(it["url"])]

    candidates = filters.prefilter(new, teams_cfg, log)
    kept = {c["id"] for c in candidates}
    for it in new:
        if it["id"] not in kept:
            st.mark_seen(state, it)  # נפסל בסינון הזול - לא בודקים שוב

    # כפילות לפי כותרת מול מה שכבר נשלח ומול פריטים אחרים באותה ריצה
    recent_titles = [s["orig"] for s in state["sent"]]
    unique = []
    for it in sorted(candidates, key=lambda x: -x["ts"]):
        if filters.is_near_duplicate(it["title"], recent_titles + [u["title"] for u in unique]):
            st.mark_seen(state, it)
            continue
        unique.append(it)

    # שם קבוצה בכותרת -> ישר לסיכום. בלי שם קבוצה (אתרים ישראליים כלליים) -> מיון כותרות קודם
    direct = [it for it in unique if it["matched"]]
    unsure = [it for it in unique if not it["matched"]]
    log(f"[run] new={len(new)} direct={len(direct)} unsure={len(unsure)}")

    sent_count, called = 0, False
    try:
        queue = list(direct)
        if unsure and now - state.get("last_triage", 0) >= TRIAGE_INTERVAL and state["triages"] < DAILY_TRIAGES:
            batch = unsure[:TRIAGE_BATCH]
            state["last_triage"] = now
            try:
                verdicts = d["triage"](batch, teams, state["sent"][-20:], log)
                state["triages"] += 1
            except llm.LLMUnavailable as e:
                verdicts = []  # מיון נכשל - לא עוצרים את הסיכומים של ידיעות עם שם קבוצה בכותרת
                log(f"[run] triage failed, continuing with direct items: {e}")
            called = True
            for it, v in zip(batch, verdicts):
                if not v.get("keep", True) or v.get("dup"):
                    st.mark_seen(state, it)
                    continue
                if v.get("team") in by_key:
                    it["matched"] = [v["team"]]
                queue.append(it)
        # מה שלא נכנס לריצה הזו נשאר "לא נראה" ויטופל בריצה הבאה

        for it in interleave_by_source(queue)[:SUMMARIES_PER_RUN]:
            if state["summaries"] >= DAILY_SUMMARIES:
                raise llm.LLMUnavailable("daily summary cap reached")
            if called:
                d["pause"](PAUSE)
            if not it.get("text"):
                got = d["article"](it["url"])
                it["text"], pub = got if isinstance(got, tuple) else (got, None)
                if is_stale(pub):
                    st.mark_seen(state, it)  # ידיעה ישנה שהופיעה שוב בעמוד הבית - לא שולחים ולא מבזבזים מכסה
                    log(f"[run] skip stale ({pub}): {it['title'][:60]}")
                    continue
            res = d["summarize"](it, teams, state["sent"][-15:], log)
            called = True
            state["summaries"] += 1
            st.mark_seen(state, it)

            team = by_key.get(res.get("team"))
            tier = res.get("tier")
            if res.get("sport", "football") != "football":
                continue  # כדורסל וענפים אחרים לא נשלחים, גם אם שם המועדון זהה
            if not res.get("relevant") or res.get("dup") or team is None or tier not in (1, 2, 3):
                continue  # סינון קשיח: קבוצה שלא ברשימה הסגורה לא נשלחת
            if tier > team["max_tier"]:
                continue  # למשל מארסיי/מונאקו: רק "חשוב"
            if not (res.get("title") and res.get("summary")):
                continue
            d["send"](telegram.format_message(it, res, team["name"]), silent=(tier == 3))
            st.record_sent(state, it, res)
            sent_count += 1
    except llm.LLMUnavailable as e:
        log(f"[run] model unavailable, remaining items wait for next run: {e}")
    finally:
        st.save(state, STATE_PATH)
    log(f"[run] sent={sent_count} summaries_today={state['summaries']}/{DAILY_SUMMARIES} "
        f"triages_today={state['triages']}/{DAILY_TRIAGES}")


if __name__ == "__main__":
    sys.exit(run())
