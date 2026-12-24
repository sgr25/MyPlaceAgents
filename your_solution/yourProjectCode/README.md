# קוד הפרויקט

## איך מריצים (משורש הריפו)
1. `pip install -e "your_solution/yourProjectCode[dev]"`
2. בדיקת ציטוטי היומן: `python your_solution/yourProjectCode/verify_quotes.py`
3. בדיקות: `cd your_solution/yourProjectCode` ואז `python -m pytest`
4. שלב 1, משורש הריפו (דורש `GEMINI_API_KEY` ב-`.env` שבתיקיית הקוד): `python your_solution/yourProjectCode/stage1_baseline.py`. כל שש הריצות כבר קיימות ב-`runs/`, ולכן הסקריפט לא יקרא שוב למודל עבורן.

5. סוכן אחד לבד, מתוך `your_solution/yourProjectCode`: `python -m src.cli agent --name compliance --input ../stage3-agents/compliance/test_input.json --output ../stage3-agents/compliance/test_output.json`. הסוכנים `budget` ו-`itinerary` קוראים למודל ודורשים `GEMINI_API_KEY`.

הפקודה `run`, שמריצה תרחיש שלם, תתווסף בהמשך.
