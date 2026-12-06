import type { Candidate, ClipEdit, ClipState } from "../types";

function fmt(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  const m = Math.floor(s / 60);
  return `${String(m).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

function previewUrl(videoUrl: string, startSeconds: number): string {
  const m = /[?&]v=([A-Za-z0-9_-]{6,})/.exec(videoUrl);
  const id = m ? m[1] : "";
  return `https://www.youtube.com/watch?v=${id}&t=${Math.max(
    0,
    Math.round(startSeconds)
  )}s`;
}

const STATE_META: Record<ClipState, { label: string; className: string }> = {
  discovered: {
    label: "Moment discovered",
    className: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  },
  previewed: {
    label: "Previewed",
    className: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  },
  exported: {
    label: "Clip generated — downloadable",
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  },
};

const MATCH_META: Record<
  Candidate["match_type"],
  { label: string; className: string }
> = {
  exact: {
    label: "Exact match",
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  },
  fuzzy: {
    label: "Fuzzy match",
    className: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  },
  fallback: {
    label: "AI timestamps only",
    className: "bg-zinc-500/15 text-zinc-400 border-zinc-500/30",
  },
};

interface Props {
  candidate: Candidate;
  edit: ClipEdit;
  videoUrl: string;
  maxDuration: number | null;
  fileId: string | null;
  noSourceTooltip: string;
  clipUrl?: string | null;
  previewing?: boolean;
  onEdit: (patch: Partial<ClipEdit>) => void;
  onPreview: () => void;
  onExport: () => void;
  exporting: boolean;
}

export default function CandidateCard({
  candidate,
  edit,
  videoUrl,
  maxDuration,
  fileId,
  noSourceTooltip,
  clipUrl,
  previewing = false,
  onEdit,
  onPreview,
  onExport,
  exporting,
}: Props) {
  const c = candidate;
  const clipLen = Math.max(0.1, edit.end - edit.start);
  const state = STATE_META[edit.state];
  const match = MATCH_META[c.match_type] ?? MATCH_META.fallback;
  const exported = edit.state === "exported" || Boolean(clipUrl);

  function setStart(v: number) {
    const start = Math.min(Math.max(0, v), edit.end - 0.5);
    onEdit({ start });
  }
  function setEnd(v: number) {
    const cap = maxDuration ?? Number.MAX_SAFE_INTEGER;
    const end = Math.min(Math.max(edit.start + 0.5, v), cap);
    onEdit({ end });
  }
  function setPreferredDuration(v: number) {
    const d = Math.max(1, v);
    onEdit({ duration: d, end: edit.start + d });
  }

  return (
    <div className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4 flex flex-col gap-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="text-xs font-mono text-zinc-400">
              #{fmt(c.start_seconds)}–{fmt(c.end_seconds)}
            </span>
            <span className="rounded-full bg-violet-500/15 border border-violet-500/30 text-violet-300 text-[11px] px-2 py-0.5 uppercase tracking-wide">
              {c.category}
            </span>
            <span
              className={`rounded-full border text-[11px] px-2 py-0.5 ${state.className}`}
            >
              {state.label}
            </span>
            <span
              className={`rounded-full border text-[11px] px-2 py-0.5 ${match.className}`}
              title={
                c.fallback_match
                  ? "Transcript match failed; using Gemini timestamps."
                  : `Clip boundaries aligned to the word-level transcript (${c.match_type}).`
              }
            >
              {match.label}
            </span>
          </div>
          <h3 className="mt-1 font-semibold leading-snug">{c.title}</h3>
        </div>
        <div className="text-right shrink-0">
          <div className="text-lg font-bold text-fuchsia-300">
            {c.catchiness_score.toFixed(1)}
            <span className="text-xs text-zinc-500">/10</span>
          </div>
          <div className="text-[11px] text-zinc-500">
            catchiness · conf {(c.confidence * 100).toFixed(0)}%
          </div>
        </div>
      </div>

      <p className="text-sm text-zinc-300">{c.hook_description}</p>
      {c.quoted_transcript && (
        <blockquote className="border-l-2 border-sky-500/50 pl-3 text-sm italic text-zinc-300">
          <span className="not-italic text-[11px] text-zinc-500 block">
            Matched dialogue:
          </span>
          “{c.quoted_transcript}”
        </blockquote>
      )}
      {c.why_it_works && (
        <p className="text-sm text-zinc-400">
          <span className="text-zinc-500 font-medium">Why it works: </span>
          {c.why_it_works}
        </p>
      )}
      {c.context_summary && (
        <details className="text-sm text-zinc-400">
          <summary className="cursor-pointer text-zinc-500">
            Context ({fmt(c.context_start_seconds)}–{fmt(c.context_end_seconds)})
          </summary>
          <p className="mt-1">{c.context_summary}</p>
        </details>
      )}

      {/* Actual Generated MP4 In-Card Video Player */}
      {clipUrl && (
        <div className="rounded-lg overflow-hidden bg-black border border-zinc-700 flex flex-col">
          <video
            key={clipUrl}
            src={clipUrl}
            controls
            preload="metadata"
            className="w-full max-h-72 bg-black rounded-t-lg"
          />
          <div className="bg-zinc-950 px-3 py-1.5 flex items-center justify-between text-xs text-zinc-400 border-t border-zinc-800">
            <span className="text-emerald-400 font-medium flex items-center gap-1.5">
              <span className="size-2 rounded-full bg-emerald-400 animate-pulse"></span>
              Generated Clip Preview ({clipLen.toFixed(1)}s)
            </span>
            <span className="font-mono text-[11px] text-zinc-500">HTML5 MP4</span>
          </div>
        </div>
      )}

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-sm">
        <label className="flex flex-col gap-1">
          <span className="text-[11px] text-zinc-500">In point (s)</span>
          <input
            type="number"
            min={0}
            step={0.5}
            value={edit.start}
            onChange={(e) => setStart(Number(e.target.value))}
            className="rounded-md bg-zinc-800 border border-zinc-700 px-2 py-1"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-[11px] text-zinc-500">Out point (s)</span>
          <input
            type="number"
            min={0}
            step={0.5}
            value={edit.end}
            onChange={(e) => setEnd(Number(e.target.value))}
            className="rounded-md bg-zinc-800 border border-zinc-700 px-2 py-1"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-[11px] text-zinc-500">Export duration (s)</span>
          <input
            type="number"
            min={1}
            step={1}
            value={Math.round(clipLen)}
            onChange={(e) => setPreferredDuration(Number(e.target.value))}
            className="rounded-md bg-zinc-800 border border-zinc-700 px-2 py-1"
          />
        </label>
        <div className="flex flex-col justify-end gap-1">
          <label className="flex items-center gap-2 text-xs text-zinc-300">
            <input
              type="checkbox"
              checked={edit.vertical}
              onChange={(e) => onEdit({ vertical: e.target.checked })}
            />
            9:16 vertical
          </label>
          <label className="flex items-center gap-2 text-xs text-zinc-300">
            <input
              type="checkbox"
              checked={edit.precise}
              onChange={(e) => onEdit({ precise: e.target.checked })}
            />
            Exact frames (re-encode)
          </label>
        </div>
      </div>
      {/* Contextual warnings for export settings */}
      <div className="flex flex-col gap-0.5">
        {!edit.precise && (
          <p className="text-[11px] text-amber-400/80">
            ⚡ Fast trim — cut may shift up to ~2s to the nearest keyframe.
          </p>
        )}
        {edit.precise && (
          <p className="text-[11px] text-sky-400/80">
            🎯 Precise trim — re-encodes video for exact frame boundaries.
          </p>
        )}
        {edit.vertical && (
          <p className="text-[11px] text-violet-400/80">
            📱 Vertical crops to a 9:16 window without upscaling.
          </p>
        )}
      </div>

      <div className="flex items-center gap-3 flex-wrap">
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={edit.selected}
            onChange={(e) => onEdit({ selected: e.target.checked })}
            className="size-4 accent-fuchsia-500"
          />
          Select for export
        </label>
        <button
          onClick={onPreview}
          disabled={!fileId || previewing || exporting}
          title={!fileId ? noSourceTooltip : undefined}
          className="rounded-lg bg-sky-600 hover:bg-sky-500 px-3 py-1.5 text-sm disabled:opacity-40 disabled:cursor-not-allowed font-medium"
        >
          {previewing ? "Generating preview…" : clipUrl ? "▶ Replay clip in card" : "▶ Preview clip in card"}
        </button>
        <button
          onClick={onExport}
          disabled={!fileId || exporting || previewing}
          title={!fileId ? noSourceTooltip : undefined}
          className="rounded-lg bg-emerald-600 hover:bg-emerald-500 px-3 py-1.5 text-sm disabled:opacity-40 disabled:cursor-not-allowed font-medium"
        >
          {exporting ? "Rendering MP4…" : "⬇ Download this clip"}
        </button>
        <a
          href={previewUrl(videoUrl, edit.start)}
          target="_blank"
          rel="noreferrer"
          className="rounded-lg bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 px-3 py-1.5 text-sm"
        >
          Watch on YouTube (no download)
        </a>
        <span className="text-[11px] text-zinc-500">
          Timestamp watch link — not a downloadable MP4
        </span>
        {exported && (
          <span className="text-xs text-emerald-300">
            ✓ Clip generated
          </span>
        )}
      </div>
    </div>
  );
}