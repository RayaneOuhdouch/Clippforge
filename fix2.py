import pathlib
p = pathlib.Path(r"c:\Users\rayan\Desktop\trim\backend\app\gemini_analysis.py")
t = p.read_text(encoding="utf-8")
# fix broken import line
t = t.replace(
    "from google import genai  # local import: optional dependency at import pathlib\nimport time",
    "from google import genai  # local import: optional dependency"
)
# ensure _is_retryable covers ECONNRESET / connection reset / broken pipe / reset
old = """def _is_retryable(exc: Exception) -> bool:
    text = _exc_text(exc)
    return (
        "500" in text
        or "503" in text
        or "429" in text
        or "unavailable" in text
        or "deadline" in text
        or "timeout" in text
        or "timed out" in text
        or "temporarily" in text
    )"""
new = """def _is_retryable(exc: Exception) -> bool:
    text = _exc_text(exc)
    return (
        "500" in text
        or "503" in text
        or "429" in text
        or "unavailable" in text
        or "deadline" in text
        or "timeout" in text
        or "timed out" in text
        or "temporarily" in text
        or "econnreset" in text
        or "econnaborted" in text
        or "epipe" in text
        or "connection reset" in text
        or "connection aborted" in text
        or "broken pipe" in text
        or "reset by peer" in text
    )"""
if old in t:
    t = t.replace(old, new)
    print("patched retryable")
else:
    print("retryable marker not found")
# also make _is_timeout_error aware of ECONNRESET? keep as retryable will cover it.
# Ensure ECONNRESET is treated as retryable with backoff, not as fatal.
# Patch the upload helper's retry condition too if present
p.write_text(t, encoding="utf-8")
print("done")
