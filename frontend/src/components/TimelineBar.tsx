import type { Candidate } from "../types";

interface Props {
  candidates: Candidate[];
  duration: number | null;
  currentTime: number;
  selected: Record<string, boolean>;
}

const CATEGORY_COLORS: Record<string, string> = {
  cinematic: "bg-violet-500",
  drama: "bg-rose-500",
  dialogue: "bg-sky-500",
  emotional: "bg-pink-500",
  suspense: "bg-amber-500",
  football: "bg-emerald-500",
  other: "bg-zinc-500",
};

function fmt(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const m = Math.floor(s / 60);
  return `${String(m).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

/** Horizontal timeline with each candidate as a colored block so overlaps
 * and gaps are visually obvious. A playhead line tracks playback. */
export default function TimelineBar({
  candidates,
  duration,
  currentTime,
  selected,
}: Props) {
  if (!duration || duration <= 0 || candidates.length === 0) return null;

  const playheadPct = Math.min(100, (currentTime / duration) * 100);

  return (
    <div className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4 flex flex-col gap-2">
      <div className="flex items-center justify-between text-xs text-zinc-400">
        <span className="font-semibold">Timeline</span>
        <span>{candidates.length} clips · source {fmt(duration)}</span>
      </div>
      <div className="relative h-10 w-full rounded-lg bg-zinc-800 overflow-hidden">
        {candidates.map((c) => {
          const left = (c.start_seconds / duration) * 100;
          const width = Math.max(
            0.6,
            ((c.end_seconds - c.start_seconds) / duration) * 100
          );
          const color = CATEGORY_COLORS[c.category] ?? "bg-zinc-500";
          return (
            <div
              key={c.id}
              title={`${c.title} (${fmt(c.start_seconds)}–${fmt(c.end_seconds)})`}
              className={`absolute top-1 bottom-1 rounded ${color} ${
                selected[c.id] ? "ring-2 ring-white" : "opacity-80"
              }`}
              style={{ left: `${left}%`, width: `${width}%` }}
            />
          );
        })}
        {/* playhead */}
        <div
          className="absolute top-0 bottom-0 w-0.5 bg-white"
          style={{ left: `${playheadPct}%` }}
        />
      </div>
      <div className="flex gap-3 flex-wrap text-[11px] text-zinc-500">
        {Object.entries(CATEGORY_COLORS).map(([cat, cls]) => (
          <span key={cat} className="flex items-center gap-1">
            <span className={`inline-block size-2 rounded-sm ${cls}`} />
            {cat}
          </span>
        ))}
      </div>
    </div>
  );
}
