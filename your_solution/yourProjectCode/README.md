# קוד הפרויקט

**סטטוס:** שלבים 1 עד 3 הושלמו. בשלב 4 התזמור והפקודה `run` בנויים ונבדקו עם מודל מדומה. הרצה חיה של ארבעת התרחישים עוד לא נעשתה.

## איך מריצים

דרוש Python 3.11 ומעלה. ההוראות נבדקו בסביבה ריקה ב-Windows עם Python 3.12.

1. **התקנה**, משורש הריפו (מומלץ בתוך סביבה וירטואלית):
   ```bash
   pip install -e "your_solution/yourProjectCode[dev]"
   cd your_solution/yourProjectCode
   ```
   שאר הפקודות רצות מתוך `your_solution/yourProjectCode`.
2. **בדיקות**, בלי מפתח ובלי קריאות למודל:
   ```bash
   python -m pytest
   ```
3. **סוכן התאימות**, קוד בלבד, גם הוא בלי מפתח:
   ```bash
   python -m src.cli agent --name compliance --input ../stage3-agents/compliance/test_input.json --output .runs/compliance.json
   ```
4. **מפתח לסוכנים שקוראים למודל:** מעתיקים את `.env.example` ל-`.env` וממלאים את `GEMINI_API_KEY`. שאר השדות יכולים להישאר ריקים. `.env` לא נכנס ל-git.
   ```bash
   cp .env.example .env
   ```
5. **`budget` או `itinerary`:** קריאה אחת למודל, ועד 3 בקשות אם יש שגיאה זמנית. קריאה יכולה לארוך כמה דקות.
   ```bash
   python -m src.cli agent --name budget --input ../stage3-agents/budget/test_input.json --output .runs/budget.json
   ```
6. **תרחיש שלם עם כל הצוות** (דורש מפתח):
   ```bash
   python -m src.cli run --scenarios s2
   ```
   בלי `--scenarios` רצים כל התרחישים. הפלט נכתב ל-`your_solution/outputs/`, ורק אם עבר את כל הבדיקות. תרחיש גמור לא רץ שוב, אלא אם מוסיפים `--force`. תשובות המודל נשמרות, ולכן ריצה שנקטעה ממשיכה מאותה נקודה. `--no-cache` מבקש תשובות חדשות.
   קוד יציאה: 0 תקין, 1 צריך לבדוק למה אין תוצאה, 2 לתקן הגדרה או לחכות ולהריץ שוב.

בסעיפים 3 ו-5 הפלט נכתב ל-`.runs/`, שלא נכנסת ל-git, כדי לא לדרוס את הקבצים שהוגשו.

## שלב 1

- בדיקת הציטוטים ביומן הכשלים: `python verify_quotes.py`
- הסוכן היחיד: `python stage1_baseline.py` (דורש מפתח). שש ההרצות כבר שמורות, ולכן הסקריפט לא יקרא שוב למודל עבורן.

## מה יש איפה

| תיקייה | תוכן |
|---|---|
| `src/agents/` | שלושת הסוכנים |
| `src/tools/` | חישוב עלות, כללים, איכות ובניית הקלט לסוכנים |
| `src/orchestrator/` | סוכן הנסיעות: סבבים, פסילות, חלופות, יומן, בדיקה אחרונה וניסוח |
| `prompts/` | הפרומפטים |
| `specs/` | המפרט, התכנון והמשימות |
| `docs/` | ההכרעות והדיונים |
