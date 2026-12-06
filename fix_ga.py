import pathlib
p=pathlib.Path("c:/Users/rayan/Desktop/trim/backend/app/gemini_analysis.py")
t=p.read_text(encoding="utf-8")
t=t.replace("from google import genai  # local import: optional dependency at import pathlib\nimport time","from google import genai  # local import: optional dependency at import time")
p.write_text(t,encoding="utf-8")
print("fixed")
