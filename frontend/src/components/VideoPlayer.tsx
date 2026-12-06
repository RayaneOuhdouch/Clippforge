import { useEffect, useRef, useState } from "react";
import type { Candidate, ClipEdit } from "../types";

interface Props {
  fileId: string | null;
  sourceUrl: string; // youtube url (secondary)
  candidates: Candidate[];
  edits: Record<string, ClipEdit>;
  loop: boolean;
  onTimeUpdate?: (t: number) => void;
  onPreviewSuccess?: (candidateId: string) => void;
}

function fmt(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const m = Math.floor(s / 60);
  return `${String(m).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

/**
 * In-app preview player. Plays the user-provided source video streamed from
 * /api/source/{file_id}. Cards call preview(candidate) to seek+play; the
 * playhead indicator shows position relative to the active candidate's
 * in/out points.
 *
 * Uses the user-edited in/out points (from `edits`) as the actual seek target
 * and loop boundary — not the original Gemini timestamps.
 */
export default function VideoPlayer({
  fileId,
  sourceUrl,
  candidates,
  edits,
  loop,
  onTimeUpdate,
  onPreviewSuccess,
}: Props) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [active, setActive] = useState<Candidate | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);

  // Expose preview() to parent via a custom event so cards can trigger it.
  useEffect(() => {
    function handler(ev: Event) {
      const id = (ev as CustomEvent<string>).detail;
      const cand = candidates.find((c) => c.id === id);
      if (!cand || !videoRef.current) return;
      setActive(cand);
      const v = videoRef.current;
      // Use the user-edited start point if available, otherwise fall back to
      // the original candidate timestamp from Gemini.
      const startAt = edits[id]?.start ?? cand.start_seconds;
      v.currentTime = startAt;
      v.play()
        .then(() => {
          onPreviewSuccess?.(cand.id);
        })
        .catch(() => undefined);
    }
    window.addEventListener("clipforge:preview", handler as EventListener);
    return () =>
      window.removeEventListener("clipforge:preview", handler as EventListener);
  }, [candidates, edits, onPreviewSuccess]);

  function handleTimeUpdate() {
    const v = videoRef.current;
    if (!v) return;
    setCurrentTime(v.currentTime);
    onTimeUpdate?.(v.currentTime);
    if (active) {
      // Use the user-edited out point as the loop boundary so edits apply live.
      const outPoint = edits[active.id]?.end ?? active.end_seconds;
      const inPoint = edits[active.id]?.start ?? active.start_seconds;
      if (v.currentTime >= outPoint) {
        if (loop) {
          v.currentTime = inPoint;
        } else {
          v.pause();
        }
      }
    }
  }

  const activeStart = active ? (edits[active.id]?.start ?? active.start_seconds) : 0;
  const activeEnd   = active ? (edits[active.id]?.end   ?? active.end_seconds)   : 0;

  const inWindow =
    active !== null && currentTime >= activeStart && currentTime <= activeEnd;
  const progressPct =
    active && activeEnd > activeStart
      ? Math.max(
          0,
          Math.min(
            100,
            ((currentTime - activeStart) / (activeEnd - activeStart)) * 100
          )
        )
      : 0;

  return (
    <section className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4 flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <h2 className="font-semibold">2 · Preview</h2>
        <span className="text-[11px] text-zinc-500">
          Plays your uploaded source file — seekable, loops optional. The
          YouTube link on each card is a secondary timestamp watch link, not a
          download.
        </span>
      </div>

      {fileId ? (
        <>
          <div className="relative w-full rounded-lg bg-black overflow-hidden max-h-[480px]">
            <video
              ref={videoRef}
              src={`/api/source/${fileId}`}
              controls
              preload="metadata"
              className="w-full rounded-lg bg-black max-h-[480px]"
              onTimeUpdate={handleTimeUpdate}
              onLoadedMetadata={(e) => setDuration(e.currentTarget.duration)}
            />
            {/* Overlay thin bar marking in_point and out_point positions relative to total duration */}
            {active && duration > 0 && (
              <div className="absolute top-2 left-3 right-3 h-1.5 rounded-full bg-zinc-900/80 border border-zinc-700/60 overflow-hidden pointer-events-none z-10">
                <div
                  className="absolute top-0 bottom-0 bg-fuchsia-500/90 rounded-full"
                  style={{
                    left: `${Math.max(0, Math.min(100, (activeStart / duration) * 100))}%`,
                    width: `${Math.max(0.6, Math.min(100, ((activeEnd - activeStart) / duration) * 100))}%`,
                  }}
                  title={`Clip window: ${fmt(activeStart)}–${fmt(activeEnd)}`}
                />
                <div
                  className="absolute top-0 bottom-0 w-1 bg-white shadow-sm"
                  style={{
                    left: `${Math.max(0, Math.min(100, (currentTime / duration) * 100))}%`,
                  }}
                />
              </div>
            )}
          </div>

          {active && (
            <div className="flex flex-col gap-1 text-sm">
              <div className="flex items-center justify-between text-xs text-zinc-400">
                <span>
                  Now: <span className="text-zinc-200">{active.title}</span>
                </span>
                <span>
                  {fmt(currentTime)} / {fmt(activeEnd)}
                </span>
              </div>
              <div className="h-2 w-full rounded-full bg-zinc-800 overflow-hidden">
                <div
                  className={`h-full ${inWindow ? "bg-emerald-500" : "bg-amber-500"}`}
                  style={{ width: `${progressPct}%` }}
                />
              </div>
              <div className="text-[11px] text-zinc-500">
                Playhead{" "}
                {inWindow ? "inside" : "outside"} the clip window
                ({fmt(activeStart)}–{fmt(activeEnd)}) ·{" "}
                {inWindow ? `${Math.round(progressPct)}% through` : ""}
              </div>
            </div>
          )}
          {!active && duration > 0 && (
            <div className="text-[11px] text-zinc-500">
              Click "Preview in app" on a card to jump to that moment.
            </div>
          )}
        </>
      ) : (
        <div className="rounded-lg border border-dashed border-amber-500/40 bg-amber-500/5 p-6 text-center text-sm text-zinc-300 flex flex-col items-center gap-2">
          <p className="font-medium text-amber-200">
            Source video file required to preview and export clips
          </p>
          <p className="text-xs text-zinc-400 max-w-lg">
            Use the <strong className="text-amber-300">Upload source video</strong> or <strong className="text-amber-300">Attach path</strong> control in the banner right above to provide the local video file. Once attached, in-app preview, in-card clips, and MP4 downloads are instantly unlocked.
          </p>
          <span className="text-[11px] text-zinc-500">
            Until attached, you can still check timestamps on YouTube:{" "}
            <a
              className="text-sky-400 underline"
              href={sourceUrl}
              target="_blank"
              rel="noreferrer"
            >
              Watch on YouTube (no download)
            </a>
          </span>
        </div>
      )}
    </section>
  );
}

/** Ask the player to preview a candidate by id. */
export function requestPreview(candidateId: string) {
  window.dispatchEvent(new CustomEvent("clipforge:preview", { detail: candidateId }));
}
