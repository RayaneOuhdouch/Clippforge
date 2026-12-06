import json
from pathlib import Path

base = Path(r"c:\Users\rayan\Downloads\autoclip-main\autoclip-main")
out = []
targets = [
    "backend/pipeline/clip_finder.py",
    "backend/pipeline/quality.py",
    "backend/core/shared_config.py",
    "backend/services/simple_pipeline_adapter.py",
]
for t in targets:
    p = base / t
    out.append("\n\n========== FILE: %s (exists=%s) ==========" % (t, p.is_file()))
    if p.is_file():
        try:
            out.append(p.read_text(encoding="utf-8"))
        except Exception as e:
            out.append("READ ERROR: %r" % e)

Path(r"c:\Users\rayan\Desktop\trim\_ac_dump.txt").write_text("".join(out), encoding="utf-8")
print("wrote dump, bytes:", Path(r"c:\Users\rayan\Desktop\trim\_ac_dump.txt").stat().st_size)

# Also list what backend/pipeline and backend/services actually contain
for sub in ["backend/pipeline", "backend/services", "backend/utils", "backend/prompts", "prompts"]:
    d = base / sub
    if d.is_dir():
        print("\nDIR", sub)
        for f in sorted(d.rglob("*")):
            if f.is_file():
                print("   ", f.relative_to(base).as_posix())
