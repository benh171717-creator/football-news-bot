"""קריאות למודל שפה: Groq ראשי, Gemini גיבוי. שניהם בשכבה החינמית."""
import json
import os
import re
import time

import requests

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_FALLBACK_MODEL = os.environ.get("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b")
GROQ_FALLBACK2_MODEL = os.environ.get("GROQ_FALLBACK2_MODEL", "qwen/qwen3-32b")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class LLMUnavailable(Exception):
    """אין מודל זמין כרגע (מכסה נגמרה או אין מפתח). הפריטים יחכו לריצה הבאה."""


def _groq_post(key, payload):
    return requests.post(GROQ_URL, headers={"Authorization": f"Bearer {key}"}, json=payload, timeout=60)


def _groq(system, user, model=None):
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise LLMUnavailable("no GROQ_API_KEY")
    payload = {
        "model": model or GROQ_MODEL,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }
    if "gpt-oss" in payload["model"]:
        payload["reasoning_effort"] = os.environ.get("GROQ_REASONING", "low")  # חשיבה מעמיקה יותר = פחות טעויות ופרטים מומצאים
    r = _groq_post(key, payload)
    if r.status_code == 400:
        # מצב JSON של Groq נכשל לפעמים (json_validate_failed). מנסים שוב בלי, ומחלצים את ה-JSON מהטקסט
        print(f"[llm] groq 400: {r.text[:300]}")
        payload.pop("response_format")
        r = _groq_post(key, payload)
    if r.status_code in (429, 500, 502, 503):
        raise LLMUnavailable(f"groq {r.status_code}: {r.text[:200]}")
    if not r.ok:
        raise LLMUnavailable(f"groq {r.status_code}: {r.text[:300]}")
    return r.json()["choices"][0]["message"]["content"]


def _gemini(system, user):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise LLMUnavailable("no GEMINI_API_KEY")
    r = requests.post(
        GEMINI_URL.format(model=GEMINI_MODEL),
        headers={"x-goog-api-key": key},
        json={
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
        },
        timeout=60,
    )
    if r.status_code in (429, 500, 502, 503):
        raise LLMUnavailable(f"gemini {r.status_code}")
    r.raise_for_status()
    return r.json()["candidates"][0]["content"]["parts"][0]["text"]


_HEB_QUOTE = re.compile(r'(?<=[\u0590-\u05FF])"(?=[\u0590-\u05FF])')


def _parse_json(text):
    """מחלץ את אובייקט ה-JSON מהתשובה. מתקן מירכאות בתוך קיצורים עבריים (ת"א -> ת״א) ששוברות JSON."""
    text = text.strip()
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        text = text[start:end + 1]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return json.loads(_HEB_QUOTE.sub("״", text))


def call_json(system, user, log=print):
    """מחזיר dict. מנסה Groq ואז Gemini; אם שניהם לא זמינים זורק LLMUnavailable."""
    last = None
    attempts = (
        ("groq", lambda s, u: _groq(s, u)),
        ("groq-fallback", lambda s, u: _groq(s, u, GROQ_FALLBACK_MODEL)),
        ("groq-fallback2", lambda s, u: _groq(s, u, GROQ_FALLBACK2_MODEL)),
        ("gemini", _gemini),
    )
    for name, fn in attempts:
        try:
            return _parse_json(fn(system, user))
        except LLMUnavailable as e:
            last = e
            log(f"[llm] {name} unavailable: {e}")
        except (json.JSONDecodeError, KeyError, IndexError, requests.RequestException) as e:
            last = e
            log(f"[llm] {name} error: {str(e)[:120]}")
    raise LLMUnavailable(str(last))


# ---------- שלב א': מיון כותרות (קריאה אחת לכל קבוצת כותרות) ----------

TRIAGE_SYSTEM = """אתה עורך חדשות כדורגל. תקבל רשימת כותרות ממוספרות, רשימת קבוצות במעקב, ורשימת ידיעות שכבר נשלחו.
לכל כותרת החלט:
- keep: true רק אם הידיעה עוסקת ישירות בכדורגל גברים של אחת הקבוצות במעקב (כולל נבחרת ישראל ושחקנים ישראלים בחו"ל). ענפים אחרים (כדורסל וכו') - false. שים לב: לחלק מהמועדונים יש גם קבוצת כדורסל באותו שם (מכבי ת״א, הפועל ת״א, הפועל ירושלים). שם של שחקן כדורסל או מונח כדורסל בכותרת - false. אם אי אפשר לדעת מהכותרת לבד - true.
- team: המפתח (key) של הקבוצה המרכזית מהרשימה, או null.
- dup: המספר של ידיעה מרשימת "כבר נשלחו" אם זו אותה ידיעה בדיוק (גם אם בשפה אחרת או ממקור אחר), אחרת null. עדכון חדש באותו נושא אינו כפילות.
בתוך ערכי טקסט אל תשתמש במירכאות רגילות (\"). בקיצורים עבריים כתוב גרשיים עבריים: ת״א, בית״ר, פ״ת.
החזר JSON בלבד: {"items":[{"n":1,"keep":true,"team":"key","dup":null}]}"""


def triage(items, teams, sent_recent, log=print):
    team_lines = ", ".join(f"{t['key']}={t['name']}" for t in teams)
    sent_lines = "\n".join(f"S{i+1}. {s['title']}" for i, s in enumerate(sent_recent)) or "(אין)"
    titles = "\n".join(f"{i+1}. [{it['source']}] {it['title']}" for i, it in enumerate(items))
    user = f"קבוצות במעקב: {team_lines}\n\nכבר נשלחו:\n{sent_lines}\n\nכותרות:\n{titles}"
    res = call_json(TRIAGE_SYSTEM, user, log)
    by_n = {int(r.get("n", 0)): r for r in res.get("items", []) if isinstance(r, dict)}
    out = []
    for i, it in enumerate(items):
        r = by_n.get(i + 1, {"keep": True, "team": None, "dup": None})  # אם המודל דילג - לא מאבדים ידיעה
        out.append(r)
    return out


# ---------- שלב ב': סיכום כתבה ----------

SUMMARY_SYSTEM = """אתה עורך חדשות כדורגל שכותב בעברית טבעית ותקינה. תקבל כתבה (בכל שפה) ורשימת קבוצות במעקב.
כללים מחייבים:
0. אתה כותב לקהל אוהדים בעלי ידע. דיוק חשוב מכל: עדיף ידיעה קצרה ונכונה מידיעה ארוכה עם פרט לא מדויק.
1. השתמש אך ורק במידע שמופיע בטקסט שקיבלת. אסור להוסיף פרטים, מספרים, שמות, תוצאות, דקות או הקשר מהידע שלך. אם פרט לא כתוב - הוא לא נכנס. אם שני מקומות בטקסט סותרים זה את זה - אל תכתוב את הפרט הסותר.
1א. הבחנה בין עובדה לדיווח: אם הכתבה מדווחת על שמועה, "לפי דיווחים", "מקורות אומרים" או מצטטת מקור אחר - כתוב זאת במפורש ("דווח ש...", "לפי X"). אסור להפוך שמועה לעובדה. certainty: "official" (הודעה רשמית, תוצאה, עובדה מוגמרת), "reported" (דיווח של עיתונאי או כלי תקשורת מהימן שטרם אושר), "rumor" (ספקולציה, ״מתעניין״, ״שוקל״, מקור לא מזוהה).
1ב. שמות: שמות שחקנים בתעתיק העברי המקובל באתרי הספורט בישראל (ימאל, לוואנדובסקי, מבאפה, בלינגהאם, דמבלה, סלאח). שם שאינך בטוח בתעתיק שלו - השאר באותיות לטיניות. שמות קבוצות ישראליות לפי הכתוב בכתבה.
1ג. מונחי כדורגל נכונים: נבדל, הרחקה (כרטיס אדום), כרטיס צהוב, פנדל, דמי העברה, סעיף שחרור, השאלה עם אופציית רכישה, קרע ברצועה הצולבת, שרירי הירך האחוריים. אל תתרגם מילולית ביטויים כמו clean sheet (שער נקי / לא ספג), hat-trick (שלושער), brace (צמד), loan (השאלה).
1ד. תוצאות: כתוב תמיד בבירור מי ניצחה ומי שיחקה בבית. אם התוצאה, המבקיעים או הדקות לא כתובים בבירור - אל תכלול אותם.
1ה. אם הכתבה אינה חדשות של ממש (טיפים להימורים, תחזיות, סקירה היסטורית, תוכן מקדם, טור דעה ללא ידיעה חדשה) - tier: 3 או relevant: false.
2. summary: הכתבה עצמה, מתומצתת, בסגנון פוסט בערוץ חדשות ספורט בטלגרם שאפשר להעביר הלאה כמו שהוא. 6-9 משפטים (בערך 750-1200 תווים, אבל רק אם יש בכתבה מספיק תוכן אמיתי - לא למלא), בשתי פסקאות קצרות. חייב לכלול את כל הפרטים המהותיים שבכתבה: מה קרה, מי מעורב, מספרים (סכומים, תוצאות, דקות, תאריכים, אורך חוזה), הרקע וההקשר שמופיעים בכתבה, ומה הצעד הבא. מותר ציטוט מרכזי אחד, משולב בתוך הטקסט, אבל הסיכום לא יכול להיות רק ציטוטים. כתיבה עיתונאית זורמת, ברורה ומעניינת. בלי דעות, בלי סימני קריאה מיותרים ובלי אימוג'ים.
3. אם הטקסט קצר מדי או קטוע (חומת תשלום) ואין בו מספיק תוכן לכתבה של ממש - partial: true.
3א. title: כותרת עיתונאית קצרה וברורה בעברית, עד 12 מילים, שאומרת מה קרה.
4. שמות שחקנים ומועדונים בתעתיק העברי המקובל. מונחי כדורגל תקינים.
5. relevant: true רק אם הכתבה עוסקת ישירות בכדורגל גברים של אחת הקבוצות במעקב. שים לב: למכבי ת״א, הפועל ת״א, הפועל ירושלים, ריאל מדריד, ברצלונה, באיירן ואחרות יש גם קבוצות כדורסל. כתבה על כדורסל (ליגת ווינר, יורוליג, NBA, שחקני כדורסל) - relevant: false.
5א. sport: "football" לכדורגל, "basketball" לכדורסל, "other" לכל ענף אחר.
6. tier: 1 = חשוב (העברה שנסגרה או קרובה מאוד, פציעה של שחקן מרכזי, פיטורי/מינוי מאמן, תוצאת משחק, הודעה רשמית גדולה). 2 = בינוני (הרכב, שמועת העברה ממקור רציני, ציטוט משמעותי, עונש). 3 = שולי (ראיון כללי, פרשנות, צבע, סטטיסטיקה, ידיעה צדדית).
7. category: אחד מ: transfer, injury, result, lineup, coach, quote, official, other.
8. cited_source: אם הכתבה מצטטת דיווח של גוף תקשורת אחר (למשל "לפי המארקה") - שם הגוף, אחרת null.
9. dup: אם זו אותה ידיעה בדיוק כמו אחת מרשימת "כבר נשלחו" (גם אם ממקור אחר או בשפה אחרת) - המספר שלה, אחרת null. עדכון חדש באותו נושא אינו כפילות.
בתוך ערכי טקסט אל תשתמש במירכאות רגילות (\"). בקיצורים עבריים כתוב גרשיים עבריים: ת״א, בית״ר, פ״ת.
החזר JSON בלבד: {"relevant":true,"sport":"football","team":"key או null","tier":2,"category":"transfer","title":"כותרת קצרה בעברית","summary":"...","partial":false,"certainty":"reported","cited_source":null,"dup":null}"""


def summarize(item, teams, sent_recent, log=print):
    team_lines = ", ".join(f"{t['key']}={t['name']}" for t in teams)
    sent_lines = "\n".join(f"{i+1}. {s['title']}" for i, s in enumerate(sent_recent)) or "(אין)"
    body = item.get("text") or ""
    if len(body) < 200:
        body = f"{item['summary']}\n(זה כל הטקסט שזמין - הכתבה המלאה לא נגישה)"
    user = (
        f"קבוצות במעקב: {team_lines}\n\nכבר נשלחו:\n{sent_lines}\n\nמקור: {item['source']}\nכותרת מקורית: {item['title']}\n\nטקסט הכתבה:\n{body}"
    )
    res = call_json(SUMMARY_SYSTEM, user, log)
    if len(item.get("text") or "") < 200:
        res["partial"] = True  # לא סומכים על המודל שיודה שהטקסט חסר
    return res


DUP_SYSTEM = """אתה עורך חדשות כדורגל. תקבל ידיעה חדשה ורשימת ידיעות שכבר נשלחו ב-24 השעות האחרונות.
קבע אם הידיעה החדשה מדווחת על אותו אירוע כמו אחת הידיעות שנשלחו: אותה פציעה של אותו שחקן, אותה העברה, אותו משחק ותוצאה, אותו מינוי או פיטורים, אותה הצהרה.
כתיב שונה של שמות (ימאל / ימל / Yamal), שפה אחרת, מקור אחר או זווית קצת אחרת - עדיין אותו אירוע.
לא כפילות רק אם יש התפתחות מהותית חדשה (למשל: השמועה הפכה לרשמית, נחתם חוזה, נקבע משך היעדרות שלא היה ידוע).
החזר JSON בלבד: {"dup": מספר הידיעה שנשלחה או null}"""


def is_duplicate(res, sent_recent, log=print):
    if not sent_recent:
        return False
    sent_lines = "\n".join(
        f"{i+1}. {s['title']} - {s.get('summary', '')[:200]}" for i, s in enumerate(sent_recent)
    )
    user = f"ידיעה חדשה:\n{res['title']}\n{res['summary'][:500]}\n\nכבר נשלחו:\n{sent_lines}"
    out = call_json(DUP_SYSTEM, user, log)
    return bool(out.get("dup"))


def pause(seconds):
    time.sleep(seconds)
