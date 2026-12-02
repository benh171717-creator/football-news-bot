# בוט חדשות כדורגל לטלגרם

הבוט בודק כל 5 דקות מקורות ספורט, מסנן רק ידיעות על הקבוצות שברשימה, מסכם אותן בעברית ושולח לטלגרם עם דירוג 🔴 חשוב / 🟡 בינוני / ⚪ שולי. רץ בחינם על GitHub Actions.

## סודות (Settings -> Secrets and variables -> Actions)

- `TELEGRAM_BOT_TOKEN` - הטוקן מ-BotFather
- `TELEGRAM_CHAT_ID` - ה-ID של הצ'אט שאליו נשלחות ההודעות
- `GROQ_API_KEY` - מ-https://console.groq.com
- `GEMINI_API_KEY` - (רשות, גיבוי) מ-https://aistudio.google.com

## הפעלה

1. Actions -> **Check sources** -> Run workflow: טבלה של אילו מקורות עובדים.
2. מקור שנכשל: `"enabled": false` ב-`config/sources.json`, או לתקן את הכתובת.
3. Actions -> **Sports news bot** -> Run workflow: תגיע הודעה "✅ הבוט פעיל", ומשם הוא רץ לבד.

## התאמה אישית

| מה | איפה |
|---|---|
| קבוצות, כינויים, ליגיונרים, `max_tier` (3 הכל, 1 רק חשוב) | `config/teams.json` |
| מקורות, כולל ערוץ טלגרם ציבורי (`https://t.me/s/<שם>`) | `config/sources.json` |
| מכסות יומיות | משתני סביבה `DAILY_SUMMARIES`, `SUMMARIES_PER_RUN` |
| מודל | `GROQ_MODEL`, `GEMINI_MODEL` |

`state.json` הוא הזיכרון של הבוט ומתעדכן אוטומטית. מחיקה שלו מאפסת את הבוט.

## מגבלות

- GitHub מריץ משימות מתוזמנות באיחור של כמה דקות.
- כ-70 סיכומים ביום במכסה החינמית; ביום עמוס ידיעות מחכות לריצה הבאה.
- כפילויות בין שפות מזוהות ברוב המקרים, לא בכולם.
- בדיקות: `pip install -r requirements.txt pytest && python -m pytest`
