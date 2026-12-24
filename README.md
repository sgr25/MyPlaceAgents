# The Trip Quest

צוות סוכנים שמתכנן טיול קבוצתי של 5 ימים לחמישה אנשים, מתוך קטלוג סגור של טיסות, מלונות ופעילויות. מודל השפה מציע, וקוד בודק: כל סכום מחושב בקוד, וכל כלל קשיח נאכף בקוד. הצוות מתוכנן כך שאם אין תוכנית שעומדת בכל האילוצים, הוא יאמר זאת ויציע חלופות.

**כלים:** Python 3.11+, `google-genai` ו-Pydantic, בלי framework של סוכנים. המודל: `gemini-3.8-flash`.

## סטטוס

| שלב | מצב | מה יש בו |
|---|---|---|
| 1. סוכן יחיד | הושלם | [יומן הכשלים](your_solution/stage1-single-agent/failure-log.md): 6 הרצות, ואף אחת לא עברה גם את הכללים וגם את בדיקת התוכן |
| 2. תכנון הצוות | הושלם | [תפקידים](your_solution/stage2-team-design/roles.md) ו[דיאגרמה](your_solution/stage2-team-design/team-diagram.md) |
| 3. בניית הסוכנים | הושלם | [הגדרה, קלט ופלט לכל סוכן](your_solution/stage3-agents/). כל אחד נבדק לבד ועמד בקריטריונים שנקבעו מראש |
| 4. סוכן הנסיעות | בהמשך | התזמור וההרצה המלאה על ארבעת התרחישים עוד לא נבנו, ולכן `outputs/` ריקה ומסמכי שלב 4 הם עדיין תבניות |

## הצוות

| סוכן | תפקיד | איך הוא פועל |
|---|---|---|
| [`budget`](your_solution/stage3-agents/budget/agent.md) | יעד, תחבורה ולינה | מודל שפה |
| [`itinerary`](your_solution/stage3-agents/itinerary/agent.md) | לוח הפעילויות | מודל שפה |
| [`compliance`](your_solution/stage3-agents/compliance/agent.md) | בודק את הטיוטה, והיחיד שרשאי לפסול | קוד בלבד |
| `travel_agent` | מנהל את הסבבים ופונה לאדם | שלב 4 |

## הרצה מהירה

משורש הריפו. הבדיקות לא קוראות למודל ולא דורשות מפתח.

```bash
pip install -e "your_solution/yourProjectCode[dev]"
cd your_solution/yourProjectCode
python -m pytest
```

הוראות מלאות, כולל מפתח והרצת סוכן בודד: [`yourProjectCode/README.md`](your_solution/yourProjectCode/README.md).

## איך קיבלנו החלטות

- [`SPEC.md`](your_solution/yourProjectCode/specs/SPEC.md): החוזים, הכללים וטבלת הבדיקות. הקוד נכתב לפיו, בדיקות לפני קוד.
- הכרעות [שלב 2](your_solution/yourProjectCode/docs/stage2-debate/decisions.md) ו[שלב 3](your_solution/yourProjectCode/docs/stage3-debate/decisions.md): מה נשקל, מה נבחר ולמה, ואילו פערים עדיין פתוחים.

---

חומרי האתגר (`instructions_and_data/`) הם קניינה של **Place IL**. © Place IL
