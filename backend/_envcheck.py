import sys, subprocess, shutil
print("=== PYTHON ===")
print(sys.version)
print("=== IMPORT CHECKS ===")
for mod, attr in [
    ("faster_whisper", "__version__"),
    ("openai", "__version__"),
    ("yt_dlp", None),
    ("google.genai", None),
    ("httpx", "__version__"),
]:
    try:
        m = __import__(mod)
        v = getattr(m, attr, "") if attr else ""
        print(f"OK   {mod} {v}")
    except Exception as e:
        print(f"FAIL {mod}: {type(e).__name__}: {e}")
print("=== TOOLS ===")
for t in ["ffmpeg", "ffprobe", "node", "npm"]:
    print(t, "->", shutil.which(t))
