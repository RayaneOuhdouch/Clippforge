import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { AppConfig, Candidate, ClipEdit, ClipRequest, JobView } from "./types";
import {
  acquireSourceGlobal,
  attachSourcePath,
  attachSourcePathGlobal,
  downloadClip,
  downloadZip,
  exportSingleClip,
  fetchConfig,
  fetchJob,
  startAnalysis,
  startUploadAnalysis,
  uploadSource,
  uploadSourceGlobal,
  type SourceUploadResult,
} from "./api";
import CandidateCard from "./components/CandidateCard";
import ElapsedTimer from "./components/ElapsedTimer";
import ExportPanel from "./components/ExportPanel";
import HealthWidget from "./components/HealthWidget";
import { ToastStack, type Toast } from "./components/ToastStack";
import TimelineBar from "./components/TimelineBar";
import VideoPlayer from "./components/VideoPlayer";

type Phase = "input" | "analyzing" | "results";
type SourceStage = "idle" | "acquiring" | "preparing" | "ready" | "failed";

export default function App() {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [phase, setPhase] = useState<Phase>("input");
  const [url, setUrl] = useState("");
  const [inputTab, setInputTab] = useState<"youtube"|"upload">("youtube");
  const [uploadFile, setUploadFile] = useState<File|null>(null);
  const [uploadPct, setUploadPct] = useState<number|null>(null);
  const [error, setError] = useState<string | null>(null);
  const [job, setJob] = useState<JobView | null>(null);
  const [edits, setEdits] = useState<Record<string, ClipEdit>>({});
  const [loop, setLoop] = useState(true);
  const [strictOverlap, setStrictOverlap] = useState(true);
  const [extractAll, setExtractAll] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [exportingIds, setExportingIds] = useState<Record<string, boolean>>({});
  const [previewingIds, setPreviewingIds] = useState<Record<string, boolean>>({});
  const [exportErrors, setExportErrors] = useState<Record<string, string>>({});
  const [batchExporting, setBatchExporting] = useState(false);
  const [batchError, setBatchError] = useState<string | null>(null);

  // ── Global Source Attachment State ──────────────────────────────────────
  const [sourceFile, setSourceFile] = useState<SourceUploadResult | null>(null);
  const [sourceStage, setSourceStage] = useState<SourceStage>("idle");
  // Live yt-dlp acquisition stage text relayed from the backend while polling
  // /api/source/acquire/{acq_id} (e.g. "Downloading source video… 63%").
  const [acquireStage, setAcquireStage] = useState("");
  const [attachPath, setAttachPath] = useState("");
  const [attachBusy, setAttachBusy] = useState(false);
  const [attachPct, setAttachPct] = useState<number | null>(null);
  const [attachError, setAttachError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const pollRef = useRef<number | null>(null);
  const lastPctRef = useRef<number | null>(null);
  const lastPctAtRef = useRef<number>(Date.now());
  const acquisitionAttempted = useRef(new Set<string>());
  const sourceUrlRef = useRef<string | null>(null);
  const [analysisStartMs, setAnalysisStartMs] = useState<number | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const toastId = useRef(1);
  const prevStatus = useRef<string | null>(null);
  const [backendOnline, setBackendOnline] = useState(true);
  function pushToast(text: string, kind: Toast["kind"] = "info") {
    const id = toastId.current++;
    setToasts((p)=>[...p, { id, text, kind }]);
    window.setTimeout(()=> setToasts((p)=>p.filter(t=>t.id!==id)), 4200);
  }

  useEffect(() => {
    fetchConfig()
      .then((c)=>{ setConfig(c); setBackendOnline(true); })
      .catch((e) =>{ setBackendOnline(false); setError(`Backend unreachable: ${e instanceof Error ? e.message : e}`); });
    const id = window.setInterval(async ()=>{
      try { await fetchConfig(); setBackendOnline(true);} catch{ setBackendOnline(false); }
    }, 15000);
    return ()=> clearInterval(id);
  }, []);

  const acquireSourceForJob = useCallback(
    async (targetUrl: string, jobId: string) => {
      setAttachError(null);
      setAttachBusy(true);
      setSourceStage("acquiring");
      try {
        const result = await acquireSourceGlobal(
          targetUrl.trim(),
          jobId,
          (stage) => {
            // Show the backend's live acquisition stage so the user sees real
            // progress (download %, merge, validation) instead of a static
            // "Acquiring source" line that looks frozen forever.
            setAcquireStage(stage);
          }
        );
        setAcquireStage("");
        setSourceStage("preparing");
        setSourceFile(result);
        sourceUrlRef.current = targetUrl.trim();
        const updatedJob = await fetchJob(jobId);
        setJob(updatedJob);
        if (updatedJob.clips && updatedJob.clips.length > 0) {
          setEdits((prev) => {
            const next = { ...prev };
            for (const clip of updatedJob.clips || []) {
              if (next[clip.candidate_id]) {
                next[clip.candidate_id] = {
                  ...next[clip.candidate_id],
                  state: "exported",
                  clipId: clip.clip_id,
                  clipUrl: clip.download_url,
                };
              }
            }
            return next;
          });
        }
        setSourceStage("ready");
      } catch (e) {
        setSourceStage("failed");
        setAttachError(
          e instanceof Error
            ? e.message
            : `Acquisition failed: ${String(e)}. Upload your authorized source file instead.`
        );
      } finally {
        setAttachBusy(false);
      }
    },
    []
  );

  function friendlyStage(jobView: JobView): string {
    const s = jobView.stage || "";
    if (jobView.status === "analyzing") {
      if (/retry|backoff/i.test(s)) return "Gemini busy — retrying shortly…";
      if (/Calling gemini/i.test(s)) return "Sending to Gemini — waiting for AI response…";
      if (/Transcribing|transcript/i.test(s)) return "Transcribing audio for timestamp matching…";
      if (/Matching|post-process/i.test(s)) return "Matching timestamps and ranking clips…";
      return s || "Analyzing video with Gemini…";
    }
    if (jobView.status === "acquiring_source") return s || "Downloading source video…";
    if (jobView.status === "source_ready" || jobView.status === "generating_clips") {
      if (/Generating highlight/i.test(s)) return `Generating clips — ${s}`;
      return s || "Preparing clips…";
    }
    return s;
  }

  const poll = useCallback((jobId: string) => {
    if (pollRef.current) window.clearInterval(pollRef.current);
    // Safety net: never poll a job forever.  The backend bounds Gemini analysis
    // and source acquisition, but if a job wedges we still want a clear error
    // instead of a spinner that never resolves.
    // 2-min stalled-at-84% guard: if progress_pct doesn't move for 120s, abort.
    lastPctRef.current = null;
    lastPctAtRef.current = Date.now();
    const pollDeadline = Date.now() + 20 * 60 * 1000; // 20 minutes hard ceiling
    pollRef.current = window.setInterval(async () => {
      try {
        const j = await fetchJob(jobId);
        // Stall guard: any progress resets timer; 84% (+/-1) stuck for 2 min -> abort fast.
        const pct = j.progress_pct ?? 0;
        if (lastPctRef.current === null || pct !== lastPctRef.current) {
          lastPctRef.current = pct;
          lastPctAtRef.current = Date.now();
        } else if (
          pct >= 83 && pct <= 85 &&
          Date.now() - lastPctAtRef.current > 2 * 60 * 1000
        ) {
          window.clearInterval(pollRef.current!);
          pollRef.current = null;
          setSourceStage("failed");
          setError(
            `Stalled at ${pct}% for 2 minutes (stage: ${j.stage || j.status}). ` +
            "The video may be too long, private, or the source download hung. Please retry with a shorter/different video or attach a local file."
          );
          setPhase("input");
          return;
        }
        // Toasts on status changes
        if (prevStatus.current !== j.status) {
          if (j.status === "acquiring_source") pushToast("Analysis complete — highlights found — acquiring source…","success");
          else if (j.status === "source_ready" || j.status === "generating_clips") pushToast("Source acquired — generating clips…","info");
          else if (j.status === "clips_ready" || j.status === "ready") {
            const n = (j.candidates || []).length;
            if (n>0) pushToast(`Ready — ${n} highlight${n===1?"":"s"} found`,"success");
            else pushToast("Analysis finished — no highlight candidates survived filtering","info");
          } else if (j.status === "failed") pushToast(j.error_message || j.error || "Analysis failed","error");
          prevStatus.current = j.status;
        }
        setJob(j);

        if (j.status === "acquiring_source") {
          setSourceStage("acquiring");
        } else if (j.status === "source_ready" || j.status === "generating_clips") {
          setSourceStage("preparing");
        }

        const isTerminal = ["clips_ready", "ready", "failed"].includes(j.status);
        if (!isTerminal && Date.now() > pollDeadline) {
          // Non-terminal for too long → surface a clear failure and stop polling.
          window.clearInterval(pollRef.current!);
          pollRef.current = null;
          setAttachError(null);
          setSourceStage("failed");
          setError(
            j.stage
              ? `This is taking longer than expected (stuck at: ${j.stage}). Please retry.`
              : "Analysis is taking longer than expected. Please retry."
          );
          setPhase("input");
          return;
        }
        if (isTerminal) {
          window.clearInterval(pollRef.current!);
          pollRef.current = null;
          if (j.status === "clips_ready" || j.status === "ready") {
            const seed: Record<string, ClipEdit> = {};
            for (const c of j.candidates) {
              const clip = (j.clips || []).find((x) => x.candidate_id === c.id);
              seed[c.id] = {
                start: c.start_seconds,
                end: c.end_seconds,
                duration: c.recommended_duration_seconds,
                vertical: false,
                precise: false,
                selected: false,
                state: clip ? "exported" : "discovered",
                clipId: clip?.clip_id,
                clipUrl: clip?.download_url,
              };
            }
            setEdits(seed);
            setPhase("results");

            if (j.file_id && j.source_meta) {
              setSourceFile({
                file_id: j.file_id,
                filename: "source.mp4",
                duration: j.source_meta.duration_seconds,
                duration_seconds: j.source_meta.duration_seconds,
                width: j.source_meta.width,
                height: j.source_meta.height,
                fps: j.source_meta.fps,
                video_codec: j.source_meta.video_codec,
                audio_codec: j.source_meta.audio_codec,
              });
              sourceUrlRef.current = j.url;
              setSourceStage("ready");
            } else if (j.error_message || j.error) {
              setSourceStage("failed");
              setAttachError(j.error_message || j.error);
            } else if (
              !j.file_id &&
              sourceUrlRef.current !== j.url &&
              j.url &&
              !acquisitionAttempted.current.has(jobId)
            ) {
              acquisitionAttempted.current.add(jobId);
              void acquireSourceForJob(j.url, jobId);
            }
          } else {
            setError(j.error_message || j.error || "Analysis failed.");
            setPhase("input");
          }
        }
      } catch (e) {
        window.clearInterval(pollRef.current!);
        pollRef.current = null;
        setError(e instanceof Error ? e.message : String(e));
        setPhase("input");
      }
    }, 1000);
  }, [acquireSourceForJob]);

  useEffect(
    () => () => {
      if (pollRef.current) window.clearInterval(pollRef.current);
    },
    []
  );

  async function analyze() {
    if (inputTab==="upload") {
      if (!uploadFile) { setError("Please select a video file."); return; }
      setError(null); setAttachError(null); setAnalysisStartMs(Date.now()); prevStatus.current=null;
      pushToast("Uploading video...","info"); setPhase("analyzing");
      try {
        const { job_id } = await startUploadAnalysis(uploadFile, strictOverlap?0.0:undefined, (pct)=> setUploadPct(pct));
        setUploadPct(null);
        const j = await fetchJob(job_id); setJob(j); prevStatus.current=j.status; poll(job_id);
      } catch(e){ setUploadPct(null); setError(e instanceof Error?e.message:String(e)); setPhase("input"); }
      return;
    }
    setError(null);
    setAttachError(null);
    setAnalysisStartMs(Date.now());
    prevStatus.current = null;
    pushToast("Analysis started — sending to Gemini…","info");
    if (sourceUrlRef.current !== url.trim()) {
      setSourceFile(null);
      sourceUrlRef.current = null;
      setSourceStage("idle");
    } else {
      setSourceStage(sourceFile ? "ready" : "idle");
    }
    setPhase("analyzing");
    try {
      const { job_id } = await startAnalysis(
        url.trim(),
        strictOverlap ? 0.0 : undefined
      );
      const j = await fetchJob(job_id);
      setJob(j);
      prevStatus.current = j.status;
      poll(job_id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setPhase("input");
    }
  }

  // Re-analysis when post-processing toggles change (uses cache → no quota).
  const togglesInitial = useRef(false);
  useEffect(() => {
    if (!togglesInitial.current) {
      togglesInitial.current = true;
      return;
    }
    if (phase === "results" && job?.url && !attachBusy) {
      void analyze();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [strictOverlap, extractAll]);

  function updateEdit(id: string, patch: Partial<ClipEdit>) {
    setEdits((prev) => ({ ...prev, [id]: { ...prev[id], ...patch } }));
  }

  // ── Source File Attachment Handlers ──────────────────────────────────────
  async function doUploadFile(file: File) {
    setAttachError(null);
    setAttachBusy(true);
    setAttachPct(0);
    setSourceStage("preparing");
    try {
      if (job) {
        const updated = await uploadSource(job.job_id, file, setAttachPct);
        setJob(updated);
        if (updated.file_id && updated.source_meta) {
          setSourceFile({
            file_id: updated.file_id,
            filename: file.name,
            duration: updated.source_meta.duration_seconds,
            duration_seconds: updated.source_meta.duration_seconds,
            width: updated.source_meta.width,
            height: updated.source_meta.height,
            fps: updated.source_meta.fps,
            video_codec: updated.source_meta.video_codec,
            audio_codec: updated.source_meta.audio_codec,
          });
          sourceUrlRef.current = updated.url;
        }
        if (updated.clips && updated.clips.length > 0) {
          setEdits((prev) => {
            const next = { ...prev };
            for (const clip of updated.clips || []) {
              if (next[clip.candidate_id]) {
                next[clip.candidate_id] = {
                  ...next[clip.candidate_id],
                  state: "exported",
                  clipId: clip.clip_id,
                  clipUrl: clip.download_url,
                };
              }
            }
            return next;
          });
        }
      } else {
        const result = await uploadSourceGlobal(file, setAttachPct);
        setSourceFile(result);
        sourceUrlRef.current = null;
      }
      setSourceStage("ready");
    } catch (e) {
      setSourceStage("failed");
      setAttachError(e instanceof Error ? e.message : String(e));
    } finally {
      setAttachBusy(false);
      setAttachPct(null);
    }
  }

  async function doAttachPath() {
    if (!attachPath.trim()) return;
    setAttachError(null);
    setAttachBusy(true);
    setSourceStage("preparing");
    try {
      if (job) {
        const updated = await attachSourcePath(job.job_id, attachPath.trim());
        setJob(updated);
        if (updated.file_id && updated.source_meta) {
          setSourceFile({
            file_id: updated.file_id,
            filename: attachPath.trim().split(/[\\/]/).pop() || "source.mp4",
            duration: updated.source_meta.duration_seconds,
            duration_seconds: updated.source_meta.duration_seconds,
            width: updated.source_meta.width,
            height: updated.source_meta.height,
            fps: updated.source_meta.fps,
            video_codec: updated.source_meta.video_codec,
            audio_codec: updated.source_meta.audio_codec,
          });
          sourceUrlRef.current = updated.url;
        }
        if (updated.clips && updated.clips.length > 0) {
          setEdits((prev) => {
            const next = { ...prev };
            for (const clip of updated.clips || []) {
              if (next[clip.candidate_id]) {
                next[clip.candidate_id] = {
                  ...next[clip.candidate_id],
                  state: "exported",
                  clipId: clip.clip_id,
                  clipUrl: clip.download_url,
                };
              }
            }
            return next;
          });
        }
      } else {
        const result = await attachSourcePathGlobal(attachPath.trim());
        setSourceFile(result);
        sourceUrlRef.current = null;
      }
      setSourceStage("ready");
      setAttachPath("");
    } catch (e) {
      setSourceStage("failed");
      setAttachError(e instanceof Error ? e.message : String(e));
    } finally {
      setAttachBusy(false);
    }
  }

  async function doAcquireSource() {
    const targetUrl = job?.url || url;
    if (!targetUrl.trim() || !job) return;
    acquisitionAttempted.current.add(job.job_id);
    await acquireSourceForJob(targetUrl, job.job_id);
  }

  // Active source file_id (from global state or attached job)
  const activeFileId = sourceFile?.file_id ?? job?.file_id ?? null;
  const hasSource = Boolean(activeFileId);

  // Metadata strip string: e.g. "episode.mp4 · 183s · 1920×1080 · 30fps · H.264"
  function fmtSourceMeta(): string {
    const filename = sourceFile?.filename || "source.mp4";
    const durSec =
      sourceFile?.duration_seconds ??
      sourceFile?.duration ??
      job?.source_meta?.duration_seconds ??
      0;
    const w = sourceFile?.width ?? job?.source_meta?.width ?? 0;
    const h = sourceFile?.height ?? job?.source_meta?.height ?? 0;
    const fps = sourceFile?.fps ?? job?.source_meta?.fps ?? 0;
    const codec = sourceFile?.video_codec ?? job?.source_meta?.video_codec ?? "";

    const parts: string[] = [filename, `${Math.round(durSec)}s`];
    if (w && h) parts.push(`${w}×${h}`);
    if (fps && fps > 0) {
      parts.push(Number.isInteger(fps) ? `${fps}fps` : `${fps.toFixed(0)}fps`);
    }
    if (codec) {
      const c = codec.toLowerCase();
      parts.push(
        c === "h264" ? "H.264" : c === "hevc" || c === "h265" ? "H.265" : codec.toUpperCase()
      );
    }
    return parts.join(" · ");
  }

  // ── Export ───────────────────────────────────────────────────────────────
  const selectedClips: ClipRequest[] = useMemo(() => {
    if (!job) return [];
    return job.candidates
      .filter((c) => edits[c.id]?.selected)
      .map((c) => {
        const e = edits[c.id];
        return {
          candidate_id: c.id,
          start_seconds: e.start,
          end_seconds: Math.max(e.start + 0.5, e.end),
          preferred_duration_seconds: e.duration,
          vertical: e.vertical,
          precise: e.precise,
        };
      });
  }, [job, edits]);

  // Coverage = union of all displayed candidates' [start, end] intervals.
  const coverage = useMemo(() => {
    const dur = job?.result?.duration_seconds ?? null;
    if (!dur || dur <= 0 || !job) return null;
    const intervals = job.candidates.map((c) => {
      const e = edits[c.id];
      return [e?.start ?? c.start_seconds, e?.end ?? c.end_seconds] as [number, number];
    });
    if (intervals.length === 0) return null;
    intervals.sort((a, b) => a[0] - b[0]);
    let unionSec = 0;
    let [curStart, curEnd] = intervals[0];
    for (let i = 1; i < intervals.length; i++) {
      const [s, e] = intervals[i];
      if (s <= curEnd) {
        curEnd = Math.max(curEnd, e);
      } else {
        unionSec += curEnd - curStart;
        curStart = s;
        curEnd = e;
      }
    }
    unionSec += curEnd - curStart;
    return { seconds: unionSec, pct: Math.min(100, (unionSec / dur) * 100) };
  }, [job, edits]);

  const matchStats = job?.match_stats ?? { exact: 0, fuzzy: 0, fallback: 0 };

  async function previewOne(candidateId: string) {
    if (!activeFileId) {
      setExportErrors((p) => ({
        ...p,
        [candidateId]: "Attach a source video file first.",
      }));
      return;
    }
    const e = edits[candidateId];
    if (!e) return;
    // If the clip is already exported, we already have the URL
    if (e.clipUrl) {
      updateEdit(candidateId, { state: "exported" });
      return;
    }

    setPreviewingIds((p) => ({ ...p, [candidateId]: true }));
    setExportErrors((p) => ({ ...p, [candidateId]: "" }));
    try {
      const res = await exportSingleClip({
        file_id: activeFileId,
        start: e.start,
        end: Math.max(e.start + 0.5, e.end),
        mode: e.precise ? "precise" : "fast",
        vertical: e.vertical,
        exact_frames: e.precise,
      });
      updateEdit(candidateId, {
        state: "exported",
        clipId: res.clip_id,
        clipUrl: res.download_url,
      });
    } catch (err) {
      setExportErrors((p) => ({
        ...p,
        [candidateId]: err instanceof Error ? err.message : String(err),
      }));
    } finally {
      setPreviewingIds((p) => ({ ...p, [candidateId]: false }));
    }
  }

  async function exportOne(candidateId: string) {
    if (!activeFileId) {
      setExportErrors((p) => ({
        ...p,
        [candidateId]: "Attach a source video file first.",
      }));
      return;
    }
    const e = edits[candidateId];
    if (!e) return;
    setExportingIds((p) => ({ ...p, [candidateId]: true }));
    setExportErrors((p) => ({ ...p, [candidateId]: "" }));
    try {
      let downloadUrl = e.clipUrl;
      if (!downloadUrl) {
        const res = await exportSingleClip({
          file_id: activeFileId,
          start: e.start,
          end: Math.max(e.start + 0.5, e.end),
          mode: e.precise ? "precise" : "fast",
          vertical: e.vertical,
          exact_frames: e.precise,
        });
        downloadUrl = res.download_url;
        updateEdit(candidateId, {
          state: "exported",
          clipId: res.clip_id,
          clipUrl: res.download_url,
        });
      }
      await downloadClip(downloadUrl, `clip_${candidateId}.mp4`);
      updateEdit(candidateId, { state: "exported" });
    } catch (err) {
      setExportErrors((p) => ({
        ...p,
        [candidateId]: err instanceof Error ? err.message : String(err),
      }));
    } finally {
      setExportingIds((p) => ({ ...p, [candidateId]: false }));
    }
  }

  async function batchExportZip() {
    if (!activeFileId) return;
    const selected = sortedCandidates.filter((c) => edits[c.id]?.selected);
    if (selected.length === 0) return;
    setBatchExporting(true);
    setBatchError(null);
    try {
      const clipIds: string[] = [];
      for (const c of selected) {
        const e = edits[c.id];
        setExportingIds((p) => ({ ...p, [c.id]: true }));
        try {
          let cid = e.clipId;
          if (!cid) {
            const res = await exportSingleClip({
              file_id: activeFileId,
              start: e.start,
              end: Math.max(e.start + 0.5, e.end),
              mode: e.precise ? "precise" : "fast",
              vertical: e.vertical,
              exact_frames: e.precise,
            });
            cid = res.clip_id;
            updateEdit(c.id, {
              state: "exported",
              clipId: res.clip_id,
              clipUrl: res.download_url,
            });
          }
          if (cid) {
            clipIds.push(cid);
          }
        } finally {
          setExportingIds((p) => ({ ...p, [c.id]: false }));
        }
      }
      if (clipIds.length > 0) {
        await downloadZip(clipIds);
      }
    } catch (err) {
      setBatchError(err instanceof Error ? err.message : String(err));
    } finally {
      setBatchExporting(false);
    }
  }

  const sortedCandidates = useMemo(() => {
    if (!job) return [] as Candidate[];
    return [...job.candidates].sort(
      (a, b) => b.catchiness_score - a.catchiness_score
    );
  }, [job]);

  const noSourceTooltip = "Attach a source video file first";
  const generatingClips =
    batchExporting ||
    Object.values(exportingIds).some(Boolean) ||
    Object.values(previewingIds).some(Boolean);
  const clipsGenerated = Object.values(edits).some(
    (edit) => edit.state === "exported"
  );

  return (
    <div className="mx-auto max-w-4xl px-4 py-8 flex flex-col gap-6">
      <header className="flex flex-col gap-2">
        <div className="flex items-start justify-between gap-3 flex-wrap">
          <h1 className="text-2xl font-bold tracking-tight">
            Clip<span className="text-fuchsia-400">Forge</span>
          </h1>
          <HealthWidget config={config} backendOnline={backendOnline} />
        </div>
        <p className="text-sm text-zinc-400">
          Free-first AI highlight finder for TikTok-style clips. Paste a public
          YouTube URL → get ranked moments → preview on YouTube → automatically
          acquire an eligible authorized source or attach your own file → export
          real clips with FFmpeg.
        </p>
        {config && (
          <div className="flex gap-3 flex-wrap text-[11px] text-zinc-500">
            <span>
              Model: <span className="text-zinc-300">{config.gemini_model}</span>
            </span>
            <span>
              Free-tier analyses used (24h):{" "}
              <span className="text-zinc-300">
                {config.usage.used_last_24h}
                {config.usage.unlimited
                  ? " (no limit)"
                  : ` / ${config.usage.daily_limit}`}
              </span>
            </span>
          </div>
        )}
        {config && (
          <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200">
            ⚠ {config.free_tier_notice}
          </div>
        )}
      </header>

      <section className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4 flex flex-col gap-3">
        <h2 className="font-semibold">1 · Analyze video</h2>
        <p className="text-[11px] text-zinc-400 font-medium">
          Gemini finds the moments. ClipForge automatically acquires eligible
          sources you are authorized to process; restricted videos are never
          bypassed. YouTube timestamp links remain previews, not MP4 downloads.
        </p>
        <div className="flex gap-2">
          <button onClick={()=> setInputTab("youtube")} className={`flex-1 py-1.5 text-xs font-semibold rounded-lg border ${inputTab==="youtube"?"bg-fuchsia-600 border-fuchsia-500 text-white":"bg-zinc-800 border-zinc-700 text-zinc-400"}`}>YouTube URL</button>
          <button onClick={()=> setInputTab("upload")} className={`flex-1 py-1.5 text-xs font-semibold rounded-lg border ${inputTab==="upload"?"bg-fuchsia-600 border-fuchsia-500 text-white":"bg-zinc-800 border-zinc-700 text-zinc-400"}`}>Upload Video</button>
        </div>
        {inputTab==="youtube" ? <div className="flex flex-col sm:flex-row gap-2"><input
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://www.youtube.com/watch?v=…"
            className="flex-1 rounded-lg bg-zinc-800 border border-zinc-700 px-3 py-2 text-sm"
            onKeyDown={(e) =>
              e.key === "Enter" &&
              phase !== "analyzing" &&
              !attachBusy &&
              void analyze()
            }
          />
          <button
            onClick={() => void analyze()}
            disabled={phase === "analyzing" || attachBusy || !url.trim()}
            className="rounded-lg bg-fuchsia-600 hover:bg-fuchsia-500 px-4 py-2 text-sm font-semibold disabled:opacity-40"
          >
            {phase === "analyzing" ? "Analyzing…" : attachBusy ? "Preparing source…" : "Find highlights"}
          </button>
        </div> : <div className="flex flex-col sm:flex-row gap-2"><label className="flex-1 flex items-center gap-2 rounded-lg bg-zinc-800 border border-dashed border-zinc-600 px-3 py-2 text-sm cursor-pointer hover:border-fuchsia-500"><input type="file" accept="video/*" className="hidden" onChange={(e)=> setUploadFile(e.target.files?.[0]||null)} /><span className="text-zinc-300 truncate">{uploadFile? uploadFile.name : "Choose video file (mp4/mov/webm) — or drag & drop"}</span></label><button onClick={()=> void analyze()} disabled={phase==="analyzing" || !uploadFile} className="rounded-lg bg-fuchsia-600 hover:bg-fuchsia-500 px-4 py-2 text-sm font-semibold disabled:opacity-40">{uploadPct!=null? `Uploading ${uploadPct}%` : phase==="analyzing" ? "Analyzing…" : "Analyze upload"}</button></div> }
        <div className="flex items-center gap-4 flex-wrap text-xs text-zinc-400">
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={strictOverlap}
              onChange={(e) => setStrictOverlap(e.target.checked)}
            />
            Strict non-overlap (0%)
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={!extractAll}
              onChange={(e) => setExtractAll(!e.target.checked)}
            />
            Best of (cap by duration)
          </label>
          <span className="text-zinc-500">
            {extractAll
              ? "Extract all distinct moments"
              : "Keep only the strongest moments (duration-based cap)"}
          </span>
        </div>
        {config && (
          <p className="text-[11px] text-zinc-500">
            Transcription:{" "}
            <span className={config.transcription.configured ? "text-emerald-400" : "text-amber-400"}>
              {config.transcription.configured
                ? `${config.transcription.provider} (word-level) — cuts are frame-accurate`
                : "not configured — using AI timestamps only"}
            </span>
          </p>
        )}
        {error && (
          <pre className="whitespace-pre-wrap rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-300">
            {error}
          </pre>
        )}
      </section>

      {phase === "analyzing" && job && (
        <section className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4 flex flex-col gap-3">
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div className="flex items-center gap-3 min-w-0">
              <div className="size-4 animate-spin rounded-full border-2 border-fuchsia-400 border-t-transparent shrink-0" />
              <div className="text-sm font-medium text-zinc-200 truncate">
                {friendlyStage(job)}{" "}
                {job.stage && job.stage !== friendlyStage(job) && (
                  <span className="text-xs text-zinc-400 font-normal">— {job.stage}</span>
                )}
              </div>
            </div>
            <div className="flex items-center gap-3 shrink-0">
              <ElapsedTimer sinceEpochMs={analysisStartMs} running={phase==="analyzing"} />
              <div className="text-sm font-mono font-bold text-fuchsia-400">
                {job.progress_pct ?? 10}%
              </div>
            </div>
          </div>
          <div className="h-2 w-full rounded-full bg-zinc-800 overflow-hidden">
            <div
              className="h-full bg-gradient-to-r from-fuchsia-600 to-pink-500 rounded-full transition-all duration-700 ease-out"
              style={{ width: `${Math.min(100, Math.max(5, job.progress_pct ?? 10))}%` }}
            />
          </div>
          <div className="text-[11px] text-zinc-500 flex justify-between gap-2 flex-wrap">
            <span>{friendlyStage(job).includes("Gemini") ? "Waiting for AI response…" : job.status==="analyzing" ? "Analyzing…" : job.stage || ""}</span>
            <ElapsedTimer sinceEpochMs={analysisStartMs} running={phase==="analyzing"} />
          </div>
          {job.status === "failed" && job.error_message && (
            <div className="rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-200">
              <div className="font-semibold">Failed</div>
              <div className="font-mono text-xs whitespace-pre-wrap mt-1">{job.error_message}</div>
              <button onClick={()=>void analyze()} className="mt-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 px-3 py-1 text-xs">Retry</button>
            </div>
          )}
        </section>
      )}

      {phase === "results" && job && job.status === "failed" && (
        <section className="rounded-xl border border-red-500/40 bg-red-500/10 p-4 flex flex-col gap-2">
          <div className="text-sm font-semibold text-red-200">Analysis failed</div>
          <div className="text-sm text-red-200 whitespace-pre-wrap font-mono text-xs">{job.error_message || job.error || "Unknown error"}</div>
          <button onClick={()=>void analyze()} className="self-start rounded-lg bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 px-3 py-1 text-xs">Retry</button>
        </section>
      )}
      {phase === "results" && job && (job.status === "ready" || job.status === "clips_ready") && job.candidates.length > 0 && (
        <section className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-4 flex flex-col gap-2">
          <div className="text-sm font-semibold text-emerald-200">Success — {job.candidates.length} highlight{job.candidates.length===1?"":"s"} found</div>
          {hasSource && selectedClips.length>0 && <button onClick={()=>void batchExportZip()} disabled={batchExporting} className="self-start rounded-lg bg-emerald-600 hover:bg-emerald-500 px-3 py-1.5 text-xs font-semibold disabled:opacity-40">Download all as ZIP</button>}
        </section>
      )}
      {phase === "results" && job && (
        <>
          <section
            aria-live="polite"
            className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-3"
          >
            <div className="flex flex-wrap gap-x-5 gap-y-2 text-xs">
              <span className="text-sky-300">✓ Moment discovered</span>
              <span
                className={
                  sourceStage === "acquiring"
                    ? "text-amber-300"
                    : hasSource
                    ? "text-emerald-300"
                    : sourceStage === "failed"
                    ? "text-red-300"
                    : "text-zinc-500"
                }
              >
                {sourceStage === "acquiring" ? "… " : hasSource ? "✓ " : "○ "}
                Acquiring source
                {sourceStage === "acquiring" && acquireStage && (
                  <span className="text-zinc-400"> — {acquireStage}</span>
                )}
              </span>
              <span
                className={
                  sourceStage === "preparing"
                    ? "text-amber-300"
                    : hasSource
                    ? "text-emerald-300"
                    : "text-zinc-500"
                }
              >
                {sourceStage === "preparing" ? "… " : hasSource ? "✓ " : "○ "}
                Preparing video
              </span>
              <span
                className={
                  generatingClips
                    ? "text-amber-300"
                    : clipsGenerated
                    ? "text-emerald-300"
                    : "text-zinc-500"
                }
              >
                {generatingClips ? "… " : clipsGenerated ? "✓ " : "○ "}
                Generating clips
              </span>
              <span className={hasSource && !generatingClips ? "text-emerald-300" : "text-zinc-500"}>
                {hasSource && !generatingClips ? "✓ " : "○ "}
                Ready
              </span>
            </div>
          </section>

          {/* ── Source File Attachment Section ── */}
          {hasSource ? (
            /* Metadata strip when source is attached: amber banner is hidden */
            <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-xs text-emerald-200 flex items-center justify-between gap-3 flex-wrap">
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-emerald-400 font-semibold">✓ Source attached:</span>
                <span className="font-mono">{fmtSourceMeta()}</span>
              </div>
              <button
                onClick={() => {
                  setSourceFile(null);
                  sourceUrlRef.current = null;
                  setSourceStage("idle");
                  if (job) setJob((p) => (p ? { ...p, file_id: null, source_attached: false } : null));
                }}
                className="text-zinc-400 hover:text-zinc-200 underline text-[11px]"
              >
                Change source file
              </button>
            </div>
          ) : (
            /* Banner when source file is NOT attached */
            <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 flex flex-col gap-3">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-sm text-amber-200 font-medium">
                    Acquire or attach the source video to preview and download clips
                  </p>
                  <p className="text-xs text-amber-300/80 mt-0.5">
                    Automatic acquisition may be unavailable for restricted videos. You can always attach a local source you are authorized to use.
                  </p>
                </div>
                {job?.url && (
                  <button
                    onClick={() => void doAcquireSource()}
                    disabled={attachBusy}
                    className="shrink-0 rounded-lg bg-fuchsia-600 hover:bg-fuchsia-500 px-3.5 py-1.5 text-xs text-white font-semibold shadow disabled:opacity-50"
                  >
                    {attachBusy ? "Acquiring…" : "⚡ Acquire video automatically"}
                  </button>
                )}
              </div>
              <div className="flex flex-col sm:flex-row gap-2">
                <input
                  type="file"
                  accept="video/*"
                  ref={fileRef}
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) void doUploadFile(f);
                  }}
                />
                <button
                  onClick={() => fileRef.current?.click()}
                  disabled={attachBusy}
                  className="rounded-lg bg-amber-600/30 hover:bg-amber-600/50 border border-amber-500/40 px-3 py-2 text-sm text-amber-100 disabled:opacity-50 font-medium"
                >
                  {attachBusy ? "Attaching…" : "Upload source video"}
                </button>
                <input
                  value={attachPath}
                  onChange={(e) => setAttachPath(e.target.value)}
                  placeholder="…or paste local path (e.g. C:\Videos\episode.mp4)"
                  className="flex-1 rounded-lg bg-zinc-800 border border-amber-500/30 px-3 py-2 text-sm text-zinc-100"
                  onKeyDown={(e) => e.key === "Enter" && attachPath.trim() && void doAttachPath()}
                />
                <button
                  onClick={() => void doAttachPath()}
                  disabled={attachBusy || !attachPath.trim()}
                  className="rounded-lg bg-amber-600/30 hover:bg-amber-600/50 border border-amber-500/40 px-3 py-2 text-sm text-amber-100 disabled:opacity-50 font-medium"
                >
                  Attach path
                </button>
              </div>
              {attachPct !== null && (
                <div className="text-xs text-amber-300">Uploading… {attachPct}%</div>
              )}
              {attachError && (
                <p className="text-xs text-red-300 font-mono bg-red-900/30 p-2 rounded border border-red-500/30">{attachError}</p>
              )}
            </div>
          )}

          <section className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4 flex flex-col gap-2">
            <div className="flex items-center justify-between gap-3 flex-wrap">
              <h2 className="font-semibold">
                2 · Ranked moments ({sortedCandidates.length})
              </h2>
              <label className="flex items-center gap-2 text-xs text-zinc-400">
                <input
                  type="checkbox"
                  checked={loop}
                  onChange={(e) => setLoop(e.target.checked)}
                />
                Loop preview
              </label>
            </div>
            {job.result?.video_title && (
              <p className="text-sm text-zinc-400">{job.result.video_title}</p>
            )}
            <div className="flex gap-3 flex-wrap text-[11px] text-zinc-500">
              {job.cached && (
                <span className="rounded-full bg-zinc-700/50 px-2 py-0.5">
                  cached — no quota used
                </span>
              )}
              {job.transcript_provider && (
                <span className="text-emerald-400">
                  transcript: {job.transcript_provider} (
                  {job.transcript?.length ?? 0} words)
                </span>
              )}
              {job.transcript_error && (
                <span className="text-amber-400" title={job.transcript_error}>
                  transcription unavailable
                </span>
              )}
              <span>
                matches: {matchStats.exact} exact · {matchStats.fuzzy} fuzzy ·{" "}
                {matchStats.fallback} AI-only
              </span>
            </div>
            {coverage && (
              <p className="text-xs text-zinc-400">
                Coverage (union of all clips):{" "}
                <span className="text-zinc-200">
                  {coverage.pct.toFixed(0)}%
                </span>{" "}
                of the source video ({Math.round(coverage.seconds)}s of{" "}
                {Math.round(job.result?.duration_seconds ?? 0)}s)
              </p>
            )}
          </section>

          {/* Timestamp drift warning */}
          {!job.transcript_provider && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200">
              ⚠ Timestamps are AI-generated and may drift up to a few seconds.
              Enable word-level transcription for frame-accurate cuts.
            </div>
          )}

          <VideoPlayer
            fileId={activeFileId}
            sourceUrl={job.url}
            candidates={sortedCandidates}
            edits={edits}
            loop={loop}
            onTimeUpdate={setCurrentTime}
            onPreviewSuccess={(cid) => updateEdit(cid, { state: "previewed" })}
          />

          <TimelineBar
            candidates={sortedCandidates}
            duration={job.result?.duration_seconds ?? null}
            currentTime={currentTime}
            selected={Object.fromEntries(
              sortedCandidates.map((c) => [c.id, edits[c.id]?.selected ?? false])
            )}
          />

          <div className="flex flex-col gap-4">
            {sortedCandidates.map((c) => (
              <div key={c.id} className="flex flex-col gap-1">
                <CandidateCard
                  candidate={c}
                  edit={edits[c.id]}
                  videoUrl={job.url}
                  maxDuration={job.result?.duration_seconds ?? null}
                  fileId={activeFileId}
                  noSourceTooltip={noSourceTooltip}
                  clipUrl={edits[c.id]?.clipUrl ?? null}
                  previewing={!!previewingIds[c.id]}
                  onEdit={(patch) => updateEdit(c.id, patch)}
                  onPreview={() => void previewOne(c.id)}
                  onExport={() => void exportOne(c.id)}
                  exporting={!!exportingIds[c.id]}
                />
                {exportErrors[c.id] && (
                  <p className="text-xs text-red-300 px-2 font-mono">
                    {exportErrors[c.id]}
                  </p>
                )}
              </div>
            ))}
          </div>

          <ExportPanel
            job={job}
            clips={selectedClips}
            onJobRefresh={setJob}
            onExportedClip={(cid) => updateEdit(cid, { state: "exported" })}
            onBatchZip={batchExportZip}
            batchExporting={batchExporting}
            batchError={batchError}
            hasSourceAttached={hasSource}
            sourceMetaFormatted={fmtSourceMeta()}
          />
        </>
      )}

      <footer className="text-[11px] text-zinc-600 pt-4">
        Automatic source acquisition uses yt-dlp for eligible videos only and
        never bypasses DRM or access controls. Exports are produced by FFmpeg
        from an authorized local source. YouTube links are timestamp previews,
        not downloadable files.
      </footer>
      <ToastStack toasts={toasts} />
    </div>
  );
}