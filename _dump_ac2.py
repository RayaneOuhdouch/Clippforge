import json
from pathlib import Path

base = Path(r"c:\Users\rayan\Downloads\autoclip-main\autoclip-main")
out = []
targets = [
    "backend/services/simple_pipeline_adapter.py",
    "backend/utils/speech_recognizer.py",
    "backend/services/cloud_transcription.py",
    "backend/utils/llm_client.py",
]
for t in targets:
    p = base / t
    out.append("\n\n========== FILE: %s (exists=%s) ==========" % (t, p.is_file()))
    if p.is_file():
        try:
            txt = p.read_text(encoding="utf-8")
            # limit each to 4000 lines worth to keep dump manageable but capture key logic
            lines = txt.splitlines()
            out.append("\n".join(lines[:700]))
            if len(lines) > 700:
                out.append("\n...[TRUNCATED %d more lines]" % (len(lines) - 700))
        except Exception as e:
            out.append("READ ERROR: %r" % e)

Path(r"c:\Users\rayan\Desktop\trim\_ac_dump2.txt").write_text("".join(out), encoding="utf-8")
print("wrote dump2 bytes:", Path(r"c:\Users\rayan\Desktop\trim\_ac_dump2.txt").stat().st_size)
