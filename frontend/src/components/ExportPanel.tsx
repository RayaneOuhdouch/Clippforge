import { useState } from "react";
import type { ClipRequest, ExportedClip, JobView } from "../types";
import { exportClips, fetchJob } from "../api";

interface Props {
  job: JobView;
  clips: ClipRequest[];
  onJobRefresh: (job: JobView) => void;
  onExportedClip: (candidateId: string) => void;
  onBatchZip?: () => void;
  batchExporting?: boolean;
  batchError?: string | null;
  hasSourceAttached?: boolean;
  sourceMetaFormatted?: string;
}

export default function ExportPanel({
  job,
  clips,
  onJobRefresh,
  onExportedClip,
  onBatchZip,
  batchExporting = false,
  batchError = null,
  hasSourceAttached = false,
  sourceMetaFormatted = "",
}: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const isAttached = hasSourceAttached || job.source_attached;

  async function doExport() {
    setError(null);
    setBusy(true);
    try {
      const res = await exportClips(job.job_id, clips);
      const updated = await fetchJob(job.job_id);
      onJobRefresh(updated);
      res.clips.forEach((c: ExportedClip) => onExportedClip(c.candidate_id));
      if (res.errors.length) setError(res.errors.join("\n"));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const hasExports = job.exports.length > 0;
  const zipUrl = `/api/jobs/${job.job_id}/export/zip`;

  return (
    <section className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4 flex flex-col gap-3">
      <h2 className="font-semibold">3 · Export selected clips</h2>

      <p className="text-sm text-zinc-400">
        {isAttached ? (
          <>
            Source file attached:{" "}
            <span className="text-emerald-300">
              {sourceMetaFormatted || "Source video attached"}
            </span>
          </>
        ) : (
          <>
            Attach the source video (the same file you analyzed, or its local
            copy). Exports are generated from this file only. Clips cannot be
            downloaded from YouTube links.
          </>
        )}
      </p>

      <div className="flex items-center gap-3 flex-wrap">
        <button
          onClick={() => void doExport()}
          disabled={busy || batchExporting || !isAttached || clips.length === 0}
          title={
            !isAttached
              ? "Attach a source video file first"
              : clips.length === 0
              ? "Select at least one clip using the checkbox on each card"
              : undefined
          }
          className="rounded-lg bg-fuchsia-600 hover:bg-fuchsia-500 px-4 py-2 text-sm font-semibold disabled:opacity-40 disabled:cursor-not-allowed"
        >
          {busy
            ? "Working…"
            : `Export ${clips.length} selected clip${clips.length === 1 ? "" : "s"} (FFmpeg)`}
        </button>

        {onBatchZip && (
          <button
            onClick={onBatchZip}
            disabled={busy || batchExporting || !isAttached || clips.length === 0}
            title={
              !isAttached
                ? "Attach a source video file first"
                : clips.length === 0
                ? "Select at least one clip using the checkbox on each card"
                : undefined
            }
            className="rounded-lg bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 px-4 py-2 text-sm font-semibold text-zinc-200 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            {batchExporting
              ? "Exporting & Zipping…"
              : `Download all as ZIP (${clips.length} clip${clips.length === 1 ? "" : "s"})`}
          </button>
        )}

        <span className="text-xs text-zinc-500">
          Fast trim = stream copy (keyframe aligned). "Exact frames" re-encodes
          for frame-accurate cuts. "9:16 vertical" crops without upscaling.
        </span>
      </div>

      {(error || batchError) && (
        <pre className="whitespace-pre-wrap rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-300 font-mono">
          {error || batchError}
        </pre>
      )}

      {hasExports && (
        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <h3 className="text-sm font-semibold text-emerald-300">
              Downloadable clips ({job.exports.length})
            </h3>
            {job.exports.length > 1 && (
              <a
                href={zipUrl}
                download={`clips_${job.job_id.slice(0, 8)}.zip`}
                className="rounded-lg bg-zinc-700 hover:bg-zinc-600 border border-zinc-600 px-3 py-1.5 text-xs font-semibold"
              >
                ⬇ Download all as ZIP
              </a>
            )}
          </div>
          {job.exports.map((ex) => (
            <div
              key={ex.clip_id}
              className="flex items-center justify-between gap-3 rounded-lg border border-emerald-500/30 bg-emerald-500/5 px-3 py-2 text-sm"
            >
              <div className="min-w-0">
                <div className="truncate font-medium">{ex.file_name}</div>
                <div className="text-[11px] text-zinc-400">
                  {ex.width}×{ex.height}
                  {ex.vertical ? " (9:16)" : ""} ·{" "}
                  {Math.round(ex.duration_seconds)}s · {ex.mode} ·{" "}
                  {(ex.size_bytes / 1e6).toFixed(1)} MB
                </div>
              </div>
              <a
                href={ex.download_url}
                download={ex.file_name}
                className="shrink-0 rounded-lg bg-emerald-600 hover:bg-emerald-500 px-3 py-1.5 text-xs font-semibold"
              >
                ⬇ Download MP4
              </a>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}