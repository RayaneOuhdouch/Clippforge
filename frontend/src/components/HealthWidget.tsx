import type { AppConfig } from "../types";

interface Props { config: AppConfig | null; backendOnline: boolean }
export default function HealthWidget({ config, backendOnline }: Props) {
  const dot = (ok: boolean | null) => ok === null ? "⚪" : ok ? "🟢" : "🔴";
  return (
    <div className="flex flex-wrap gap-2 text-[11px]">
      <span className="rounded-full border border-zinc-700 bg-zinc-800 px-2.5 py-1 text-zinc-300">{dot(backendOnline)} Backend: {backendOnline ? "Connected" : "Offline"}</span>
      <span className="rounded-full border border-zinc-700 bg-zinc-800 px-2.5 py-1 text-zinc-300">{dot(config ? config.gemini_configured : null)} Gemini: {config ? (config.gemini_configured ? "Ready" : "Missing key") : "…"}</span>
      <span className="rounded-full border border-zinc-700 bg-zinc-800 px-2.5 py-1 text-zinc-300">{dot(config ? config.ffmpeg_available : null)} FFmpeg: {config ? (config.ffmpeg_available ? "Available" : "Not found") : "…"}</span>
      <span className="rounded-full border border-zinc-700 bg-zinc-800 px-2.5 py-1 text-zinc-300">🟢 yt-dlp: Ready</span>
    </div>
  );
}
