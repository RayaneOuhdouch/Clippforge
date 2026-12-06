import httpx

def head(url):
    try:
        r = httpx.head(url, timeout=12.0, follow_redirects=True)
        return r.status_code
    except Exception as e:
        return f"ERR {type(e).__name__}: {e}"

def get(url, headers=None):
    try:
        r = httpx.get(url, timeout=15.0, follow_redirects=True, headers=headers or {})
        return r.status_code, (r.text[:400] if r.status_code < 500 else "")
    except Exception as e:
        return f"ERR {type(e).__name__}", str(e)[:300]

print("=== CONNECTIVITY ===")
print("pypi        HEAD ->", head("https://pypi.org/simple/"))
print("radox       HEAD ->", head("https://radoxai.com/v1/models"))
print("radox       GET  ->", get("https://radoxai.com/v1/models"))
print("youtube     HEAD ->", head("https://www.youtube.com/"))
print("gemini api  HEAD ->", head("https://generativelanguage.googleapis.com/"))
print("openai api  HEAD ->", head("https://api.openai.com/v1/models"))
