"""בודק כל מקור ב-config/sources.json ומדפיס טבלה: עובד/נכשל, כמה פריטים, ודוגמה לכותרת.
הרץ מ-GitHub (Actions -> Check sources -> Run workflow) כדי לראות מה עובד מהשרת שבו הבוט רץ."""
import json
import os
import time

from bot import fetch

ROOT = os.path.dirname(os.path.abspath(__file__))


def main():
    with open(os.path.join(ROOT, "config", "sources.json"), encoding="utf-8") as f:
        sources = json.load(f)["sources"]
    rows = ["| מקור | סוג | מצב | פריטים | הכי חדש | דוגמה |", "|---|---|---|---|---|---|"]
    for s in sources:
        try:
            items = fetch.fetch_source(s)
            if not items:
                rows.append(f"| {s['name']} | {s['type']} | ⚠️ ריק | 0 | - | `{s['url']}` |")
                continue
            newest = max(items, key=lambda x: x["ts"])
            age = "לא ידוע" if s["type"] != "rss" else f"לפני {int((time.time() - newest['ts']) / 60)} דק'"
            rows.append(f"| {s['name']} | {s['type']} | ✅ | {len(items)} | {age} | {newest['title'][:60]} |")
        except Exception as e:
            rows.append(f"| {s['name']} | {s['type']} | ❌ | 0 | - | {str(e)[:80]} `{s['url']}` |")
    report = "\n".join(rows)
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("## בדיקת מקורות\n\n" + report + "\n")


if __name__ == "__main__":
    main()
