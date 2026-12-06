import pathlib
p=pathlib.Path("c:/Users/rayan/Desktop/trim/frontend/src/App.tsx")
t=p.read_text(encoding="utf-8")
changed=False
if "inputTab" not in t:
    # import
    t=t.replace("  startAnalysis,", "  startAnalysis,\n  startUploadAnalysis,")
    # states
    t=t.replace('  const [url, setUrl] = useState("");', '  const [url, setUrl] = useState("");\n  const [inputTab, setInputTab] = useState<"youtube"|"upload">("youtube");\n  const [uploadFile, setUploadFile] = useState<File|null>(null);\n  const [uploadPct, setUploadPct] = useState<number|null>(null);')
    # analyze function - inject upload branch at top
    t=t.replace("  async function analyze() {", '  async function analyze() {\n    if (inputTab==="upload") {\n      if (!uploadFile) { setError("Please select a video file."); return; }\n      setError(null); setAttachError(null); setAnalysisStartMs(Date.now()); prevStatus.current=null;\n      pushToast("Uploading video...","info"); setPhase("analyzing");\n      try {\n        const { job_id } = await startUploadAnalysis(uploadFile, strictOverlap?0.0:undefined, (pct)=> setUploadPct(pct));\n        setUploadPct(null);\n        const j = await fetchJob(job_id); setJob(j); prevStatus.current=j.status; poll(job_id);\n      } catch(e){ setUploadPct(null); setError(e instanceof Error?e.message:String(e)); setPhase("input"); }\n      return;\n    }')
    # title
    t=t.replace("1 \u00b7 Analyze a public YouTube video","1 \u00b7 Analyze video")
    # tabs + conditional UI for input
    t=t.replace(
        '<div className="flex flex-col sm:flex-row gap-2">\n          <input',
        '<div className="flex gap-2">\n          <button onClick={()=> setInputTab("youtube")} className={`flex-1 py-1.5 text-xs font-semibold rounded-lg border ${inputTab==="youtube"?"bg-fuchsia-600 border-fuchsia-500 text-white":"bg-zinc-800 border-zinc-700 text-zinc-400"}`}>YouTube URL</button>\n          <button onClick={()=> setInputTab("upload")} className={`flex-1 py-1.5 text-xs font-semibold rounded-lg border ${inputTab==="upload"?"bg-fuchsia-600 border-fuchsia-500 text-white":"bg-zinc-800 border-zinc-700 text-zinc-400"}`}>Upload Video</button>\n        </div>\n        {inputTab==="youtube" ? <div className="flex flex-col sm:flex-row gap-2"><input'
    )
    # close youtube branch and add upload branch - find the closing of that flex div before checkbox section
    old_btn = '''          <button
            onClick={() => void analyze()}
            disabled={phase === "analyzing" || attachBusy || !url.trim()}
            className="rounded-lg bg-fuchsia-600 hover:bg-fuchsia-500 px-4 py-2 text-sm font-semibold disabled:opacity-40"
          >
            {phase === "analyzing"
              ? "Analyzing…"
              : attachBusy
              ? "Preparing source…"
              : "Find highlights"}
          </button>
        </div>'''
    new_btn = '''          <button
            onClick={() => void analyze()}
            disabled={phase === "analyzing" || attachBusy || !url.trim()}
            className="rounded-lg bg-fuchsia-600 hover:bg-fuchsia-500 px-4 py-2 text-sm font-semibold disabled:opacity-40"
          >
            {phase === "analyzing" ? "Analyzing…" : attachBusy ? "Preparing source…" : "Find highlights"}
          </button>
        </div> : <div className="flex flex-col sm:flex-row gap-2"><label className="flex-1 flex items-center gap-2 rounded-lg bg-zinc-800 border border-dashed border-zinc-600 px-3 py-2 text-sm cursor-pointer hover:border-fuchsia-500"><input type="file" accept="video/*" className="hidden" onChange={(e)=> setUploadFile(e.target.files?.[0]||null)} /><span className="text-zinc-300 truncate">{uploadFile? uploadFile.name : "Choose video file (mp4/mov/webm) — or drag & drop"}</span></label><button onClick={()=> void analyze()} disabled={phase==="analyzing" || !uploadFile} className="rounded-lg bg-fuchsia-600 hover:bg-fuchsia-500 px-4 py-2 text-sm font-semibold disabled:opacity-40">{uploadPct!=null? `Uploading ${uploadPct}%` : phase==="analyzing" ? "Analyzing…" : "Analyze upload"}</button></div> }'''
    if old_btn in t:
        t=t.replace(old_btn, new_btn)
        changed=True
    else:
        print("btn marker miss")
    p.write_text(t,encoding="utf-8")
    print("patched app", changed)
else:
    print("already")
