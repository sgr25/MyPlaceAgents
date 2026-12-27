# קוד הפרויקט

## איך מריצים
1. **התקנה** (Python 3.11+), משורש הריפו: `pip install -e "your_solution/yourProjectCode[dev]"`, ואז `cd your_solution/yourProjectCode`.
2. **בלי מפתח:** `python -m pytest` (404 בדיקות, בלי קריאה למודל).
3. **מפתח:** `cp .env.example .env`, וממלאים את `GEMINI_API_KEY`. שאר השדות יכולים להישאר ריקים.
4. **כל הצוות:** `python -m src.cli run --scenarios s2 --out .runs/out`. בלי `--scenarios` רצים כל התרחישים.

## פרטים על `run`
- **בלי `--out`** הפלט נכתב ל-`your_solution/outputs/`. שם ארבעת התרחישים כבר גמורים, ולכן `run` ידלג עליהם. `--force` מריץ אותם שוב וכותב מעל הקבצים שהוגשו.
- **המפתח נדרש תמיד,** גם כשכל התרחישים גמורים. בלעדיו: `ERR_CONFIG_MISSING_KEY`, קוד 2.
- **המטמון** (`.runs/cache`) לא ב-git. לכן הרצה מחדש בעותק נקי קוראת למודל. ריצה שנקטעה ממשיכה מהתשובות שנשמרו, ו-`--no-cache` מבקש תשובות חדשות.
- **קודי יציאה:** 0 תקין, 1 צריך לבדוק למה אין תוצאה, 2 לתקן הגדרה או לחכות ולהריץ שוב.

## סוכן בודד
`compliance` הוא קוד בלבד ולא דורש מפתח. `budget` ו-`itinerary` דורשים מפתח: קריאה אחת למודל, ועד 3 בקשות אם יש שגיאה זמנית.
```bash
python -m src.cli agent --name compliance --input ../stage3-agents/compliance/test_input.json --output .runs/compliance.json
```
לסוכן אחר מחליפים את `compliance` בשלושת המקומות.

**הבודק הרשמי**, בלי מפתח: `python ../../instructions_and_data/selfValidationTool/validate.py`

## שלב 1

- בדיקת הציטוטים ביומן הכשלים: `python verify_quotes.py`
- הסוכן היחיד: `python stage1_baseline.py` (דורש מפתח). שש ההרצות כבר שמורות, ולכן הסקריפט לא יקרא שוב למודל עבורן.

## מה יש איפה

| תיקייה / קובץ | תוכן |
|---|---|
| `src/agents/` | שלושת הסוכנים |
| `src/tools/` | חישוב עלות, כללים, איכות ובניית הקלט לסוכנים |
| `src/orchestrator/` | סוכן הנסיעות: סבבים, פסילות, חלופות, יומן, בדיקה אחרונה וניסוח |
| `prompts/` | הפרומפטים |
| `specs/` | המפרט, התכנון והמשימות |
| `docs/` | ההכרעות: [שלב 2](docs/stage2-debate/decisions.md), [שלב 3](docs/stage3-debate/decisions.md), [שלב 4](docs/stage4-debate/decisions.md) |
| [`AGENTS.md`](AGENTS.md) | כללי העבודה שלפיהם נכתב הקוד |
