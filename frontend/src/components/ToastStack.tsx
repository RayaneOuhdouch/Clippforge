export interface Toast { id:number; text:string; kind:"info"|"success"|"error" }
export function ToastStack({ toasts }: { toasts: Toast[] }) {
  return (
    <div className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 pointer-events-none" aria-live="polite">
      {toasts.map(t=>(
        <div key={t.id} className={`pointer-events-auto min-w-[240px] max-w-[min(420px,calc(100vw-2rem))] rounded-lg border px-3 py-2 text-sm shadow-lg ${t.kind==="success"?"border-emerald-500/40 bg-emerald-500/15 text-emerald-100":t.kind==="error"?"border-red-500/40 bg-red-500/10 text-red-100":"border-zinc-700 bg-zinc-800 text-zinc-100"}`}>{t.text}</div>
      ))}
    </div>
  );
}
