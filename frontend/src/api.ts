import type {
  AppConfig,
  ClipRequest,
  ExportRequest,
  ExportResponse,
  JobView,
  SingleExportResult,
} from "./types";

async function jsonOrThrow<T>(res: Response): Promise<T> {
  if (res.ok) return (await res.json()) as T;
  let message = `Request failed (${res.status})`;
  try {
    const body = await res.json();
    if (body && typeof body.detail === "string") message = body.detail;
  } catch {
    /* ignore */
  }
  throw new Error(message);
}

export async function fetchConfig(): Promise<AppConfig> {
  return jsonOrThrow(await fetch("/api/config"));
}

export async function startAnalysis(
  url: string,
  overlapThreshold?: number
): Promise<{ job_id: string }> {
  return jsonOrThrow(
    await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        mode: "gemini",
        overlap_threshold: overlapThreshold ?? null,
      }),
    })
  );
}

export async function fetchJob(jobId: string): Promise<JobView> {
  return jsonOrThrow(await fetch(`/api/jobs/${jobId}`));
}

export interface SourceUploadResult {
  file_id: string;
  filename: string;
  duration: number;
  duration_seconds: number;
  width: number;
  height: number;
  fps?: number;
  video_codec?: string;
  audio_codec?: string;
}

/** Global upload endpoint: POST /api/source/upload */
export async function uploadSourceGlobal(
  file: File,
  onProgress?: (pct: number) => void
): Promise<SourceUploadResult> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/source/upload");
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress)
        onProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as SourceUploadResult);
        } catch (err) {
          reject(err);
        }
      } else {
        let msg = `Upload failed (${xhr.status})`;
        try {
          const body = JSON.parse(xhr.responseText);
          if (body?.detail) msg = body.detail;
        } catch {}
        reject(new Error(msg));
      }
    };
    xhr.onerror = () => reject(new Error("Upload failed"));
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  });
}

/** Global path attach endpoint: POST /api/source/path */
export async function attachSourcePathGlobal(
  path: string
): Promise<SourceUploadResult> {
  return jsonOrThrow(
    await fetch("/api/source/path", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    })
  );
}

/** Global acquire endpoint via yt-dlp: POST /api/source/acquire */
export async function acquireSourceGlobal(
  url: string,
  jobId?: string,
  onStage?: (stage: string) => void
): Promise<SourceUploadResult> {
  // Request ASYNC mode.
  //
  // Without async_mode the backend ran yt-dlp inline and held this single HTTP
  // request open for the entire download (measured: 410s for a 4-minute video).
  // The browser therefore showed one endless "Acquiring source" spinner with no
  // way to report progress or give up, and the polling branch below — which has
  // the hard timeout and surfaces each stage message — was never reached.
  //
  // In async mode the POST returns immediately with an acq_id, so we can poll
  // and show real progress while bounding the total wait.
  const init = await jsonOrThrow<{
    acq_id?: string;
    file_id?: string;
    status?: string;
    [key: string]: any;
  }>(
    await fetch("/api/source/acquire", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, job_id: jobId, async_mode: true }),
    })
  );

  if (init.file_id) {
    return init as unknown as SourceUploadResult;
  }

  const acqId = init.acq_id;
  if (!acqId) throw new Error("No acquisition ID returned");

  // Poll with a hard cap so the UI never waits forever.  The backend bounds a
  // single acquisition attempt to 900s; give it a margin before we surface a
  // clear failure instead of polling indefinitely.
  const MAX_POLL_MS = 960_000;
  const POLL_INTERVAL_MS = 1000;
  const deadline = Date.now() + MAX_POLL_MS;

  while (true) {
    await new Promise((r) => setTimeout(r, POLL_INTERVAL_MS));
    const status = await jsonOrThrow<{
      status: string;
      stage?: string;
      error?: string;
      file_id?: string;
      [key: string]: any;
    }>(await fetch(`/api/source/acquire/${acqId}`));

    // Relay the backend's live stage text ("Downloading source video… 63%",
    // "Merging audio and video…", heartbeats) so the UI shows real movement
    // instead of one static "Acquiring source" line for minutes.
    if (status.stage && onStage) {
      onStage(status.stage);
    }

    if (status.status === "ready" && status.file_id) {
      return status as unknown as SourceUploadResult;
    }
    if (status.status === "failed") {
      throw new Error(status.error || "Acquisition failed");
    }
    if (Date.now() > deadline) {
      throw new Error(
        "Source acquisition is taking longer than expected and timed out. " +
          "Please retry or upload your authorized source file instead."
      );
    }
  }
}

export async function attachSourcePath(
  jobId: string,
  path: string
): Promise<JobView> {
  return jsonOrThrow(
    await fetch(`/api/jobs/${jobId}/source/path`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    })
  );
}

export async function uploadSource(
  jobId: string,
  file: File,
  onProgress?: (pct: number) => void
): Promise<JobView> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/jobs/${jobId}/source/upload`);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress)
        onProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as JobView);
        } catch (err) {
          reject(err);
        }
      } else {
        reject(new Error(`Upload failed (${xhr.status})`));
      }
    };
    xhr.onerror = () => reject(new Error("Upload failed"));
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  });
}

export async function exportClips(
  jobId: string,
  clips: ClipRequest[]
): Promise<ExportResponse> {
  return jsonOrThrow(
    await fetch(`/api/jobs/${jobId}/export`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ clips }),
    })
  );
}

/** Single-clip export (POST /api/export). */
export async function exportSingleClip(
  req: ExportRequest
): Promise<SingleExportResult> {
  return jsonOrThrow(
    await fetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(req),
    })
  );
}

/** Trigger a browser download of a generated clip by its download URL. */
export async function downloadClip(downloadUrl: string, filename?: string): Promise<void> {
  const a = document.createElement("a");
  a.href = downloadUrl;
  if (filename) a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/** Batch ZIP export: POST /api/export/zip */
export async function downloadZip(clipIds: string[]): Promise<void> {
  const res = await fetch("/api/export/zip", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ clip_ids: clipIds }),
  });
  if (!res.ok) {
    let msg = `ZIP download failed (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) msg = body.detail;
    } catch {}
    throw new Error(msg);
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "clips.zip";
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
export async function startUploadAnalysis(file: File, overlapThreshold?: number, onProgress?: (pct:number)=>void): Promise<{job_id:string}>{
 return new Promise((resolve,reject)=>{
  const xhr=new XMLHttpRequest();
  const qs=overlapThreshold!=null?`?overlap_threshold=${overlapThreshold}`:"";
  xhr.open("POST","/api/analyze/upload"+qs);
  xhr.upload.onprogress=(e)=>{ if(e.lengthComputable&&onProgress) onProgress(Math.round(e.loaded/e.total*100)); };
  xhr.onload=()=>{ if(xhr.status>=200&&xhr.status<300){ try{ resolve(JSON.parse(xhr.responseText)); }catch(e){reject(e);} } else { let m=`Upload failed (${xhr.status})`; try{const b=JSON.parse(xhr.responseText); if(b?.detail) m=b.detail;}catch{}; reject(new Error(m)); } };
  xhr.onerror=()=>reject(new Error("Upload failed"));
  const f=new FormData(); f.append("file",file); xhr.send(f);
 });
}
