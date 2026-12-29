# The Trip Quest

- **מה בנינו:** צוות סוכנים שמתכנן טיול של 5 ימים לחמישה אנשים מתוך קטלוג סגור. מודל השפה מציע, וקוד מחשב כל סכום ובודק כל כלל קשיח.
- **לראות את הצוות עובד, בלי להתקין:** [חדר הבקרה](https://sgr25.github.io/MyPlaceAgents/), הקלטה של ההרצות שהוגשו, צעד אחר צעד.
- **המחברת:** [PlaceAgents_Showcase.ipynb](your_solution/PlaceAgents_Showcase.ipynb), סיכום הפתרון, ההחלטות והתוצאות, עם פלטים שמורים.
- **כלי ומודל:** Python 3.11+, `google-genai` ו-Pydantic, בלי framework של סוכנים. המודל: `gemini-3.8-flash`.
- **התקנה:** `pip install -e "your_solution/yourProjectCode[dev]"`, ואז `cd your_solution/yourProjectCode`.
- **הרצה, בלי מפתח ובלי רשת:** **`python -m src.cli run --demo`** מריץ את כל הצוות על ארבעת התרחישים מתשובות מודל שמורות, וכותב ל-`.runs/demo` את אותן תוצאות שהוגשו.
- **בדיקות והרצה חיה:** `python -m pytest` (613 בדיקות, בלי מפתח), או `python -m src.cli run --out .runs/out` (דורש `GEMINI_API_KEY`). [הוראות מלאות](your_solution/yourProjectCode/README.md).

## תוצאות

| תרחיש | תוצאה | עלות (ש"ח) |
|---|---|---|
| s1 | אילת | 18,605 מתוך 38,000 |
| s2 | אילת, אחרי פסילה אחת ותיקון | 17,035 מתוך 17,500 |
| s3 | אילת | 18,405 מתוך 30,000 |
| s4 | אין תוכנית שעומדת בכל האילוצים. הוצעו 3 חלופות: אילת במקום חו"ל, לונדון בחריגה מהתקציב, או אתונה בוויתור על כלל הדרכון | 16,305, 25,110 או 16,640, מול 17,000 |

[קובצי הפלט](your_solution/outputs/) עברו את `validate.py`. [מגבלות ופערים שמצאנו](your_solution/stage4-travel-agent/travel-agent.md#מגבלות-ופערים-שמצאנו-בקריאה).

## השלבים

1. **סוכן יחיד:** [הפרומפט](your_solution/stage1-single-agent/prompt.md) ו[יומן הכשלים](your_solution/stage1-single-agent/failure-log.md). 6 הרצות, ואף אחת לא עברה גם את הכללים וגם את בדיקת התוכן.
2. **תכנון הצוות:** [תפקידים](your_solution/stage2-team-design/roles.md) ו[דיאגרמה](your_solution/stage2-team-design/team-diagram.md).
3. **הסוכנים:** [`budget`](your_solution/stage3-agents/budget/agent.md), [`itinerary`](your_solution/stage3-agents/itinerary/agent.md) ו-[`compliance`](your_solution/stage3-agents/compliance/agent.md), שהוא קוד בלבד והיחיד שפוסל.
4. **סוכן הנסיעות:** [הגדרה](your_solution/stage4-travel-agent/travel-agent.md), [תרשים זרימה](your_solution/stage4-travel-agent/flow.md) ו[כללים](your_solution/stage4-travel-agent/rules.md).

**איך החלטנו:** [המפרט](your_solution/yourProjectCode/specs/SPEC.md), והכרעות [שלב 2](your_solution/yourProjectCode/docs/stage2-debate/decisions.md), [שלב 3](your_solution/yourProjectCode/docs/stage3-debate/decisions.md) ו[שלב 4](your_solution/yourProjectCode/docs/stage4-debate/decisions.md).

---

חומרי האתגר (`instructions_and_data/`) הם קניינה של **Place IL**. © Place IL
