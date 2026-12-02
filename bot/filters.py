"""סינון זול לפני המודל: מילות מפתח וכפילויות לפי כותרת."""
import re
from difflib import SequenceMatcher


def _contains(text, alias):
    # גבול מילה כדי ש"Villa" לא יתפוס את "Villarreal". בעברית מתירים תחיליות (ב/ל/ש/ו/מ/ה/כ)
    if re.search(r"[A-Za-zÀ-ÿ]", alias):
        return re.search(r"(?<![A-Za-zÀ-ÿ])" + re.escape(alias) + r"(?![A-Za-zÀ-ÿ])", text, re.I) is not None
    return re.search(r"(?<![א-ת])[בלשומהכ]{0,2}" + re.escape(alias) + r"(?![א-ת])", text) is not None


def match_teams(text, teams):
    return [t["key"] for t in teams if any(_contains(text, a) for a in t["aliases"])]


def is_dropped(title, drop_keywords):
    return any(_contains(title, k) for k in drop_keywords)


def normalize(title):
    return re.sub(r"[^\w\s]", "", title.lower()).strip()


def is_near_duplicate(title, recent_titles, threshold=0.82):
    """כפילות באותה שפה (אותה ידיעה שעלתה פעמיים, או באתרים שמעתיקים כותרת)."""
    n = normalize(title)
    return any(SequenceMatcher(None, n, normalize(r)).ratio() >= threshold for r in recent_titles)


def prefilter(items, teams_cfg, log=print):
    """מחזיר רק פריטים שראויים לבדיקה במודל, עם רשימת הקבוצות שנמצאו בכותרת."""
    teams, drops = teams_cfg["teams"], teams_cfg.get("drop_keywords", [])
    out = []
    for it in items:
        hay = f"{it['title']} {it['summary']}"
        if is_dropped(it["title"], drops):
            continue
        it["matched"] = match_teams(hay, teams)
        if it.get("team_hint") and it["team_hint"] not in it["matched"]:
            it["matched"].insert(0, it["team_hint"])
        if it["prefilter"] and not it["matched"]:
            continue
        out.append(it)
    return out
