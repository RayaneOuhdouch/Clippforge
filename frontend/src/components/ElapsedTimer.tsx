import { useEffect, useState } from "react";
function fmt(s: number) { const m=Math.floor(s/60); const sec=s%60; return `${String(m).padStart(2,"0")}:${String(sec).padStart(2,"0")}`; }
export default function ElapsedTimer({ sinceEpochMs, running }: { sinceEpochMs: number | null; running: boolean }) {
  const [now, setNow] = useState(Date.now());
  useEffect(()=>{ if(!running||sinceEpochMs==null) return; const id=window.setInterval(()=>setNow(Date.now()),1000); return ()=>clearInterval(id); },[running,sinceEpochMs]);
  if (sinceEpochMs==null) return null;
  const secs = Math.max(0, Math.round((now - sinceEpochMs)/1000));
  return <span className="font-mono text-[11px] text-zinc-400 tabular-nums" title="Elapsed since job started">⏱ {fmt(secs)} elapsed</span>;
}
