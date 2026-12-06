import traceback
try:
    import faster_whisper
    print("faster_whisper OK", getattr(faster_whisper, "__version__", "?"))
    from faster_whisper import WhisperModel
    print("WhisperModel import OK")
except Exception:
    traceback.print_exc()
