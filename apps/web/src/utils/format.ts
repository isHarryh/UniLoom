import type { JobInfo } from "@/api/client";

type Translator = (key: string, params?: Record<string, unknown>) => string;

export function formatDateTime(iso: string, locale: string, dateStyle: "short" | "medium" = "medium"): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat(locale, {
    dateStyle,
    timeStyle: "medium",
  }).format(date);
}

export function formatEta(seconds: number): string {
  const rounded = Math.max(1, Math.ceil(seconds));
  if (rounded < 60) {
    return `${rounded}s`;
  }
  const mins = Math.floor(rounded / 60);
  const rem = rounded % 60;
  return rem > 0 ? `${mins}m ${rem}s` : `${mins}m`;
}

export function formatJobProgressMeta(job: JobInfo, t: Translator): string {
  const parts: string[] = [];
  if (typeof job.done === "number" && typeof job.total === "number" && job.total > 0) {
    parts.push(`${Math.trunc(job.done)} / ${Math.trunc(job.total)}`);
  }
  if (typeof job.eta_seconds === "number" && Number.isFinite(job.eta_seconds) && job.eta_seconds > 0) {
    parts.push(t("tasks.eta", { time: formatEta(job.eta_seconds) }));
  }
  return parts.join(" · ");
}

export function formatJobStats(job: JobInfo, t: Translator): string[] {
  const res = job.result;
  if (!res) {
    return [];
  }
  const stats: string[] = [];
  if (typeof res.file_count === "number") {
    stats.push(t("tasks.stats.files", { count: res.file_count }));
  }
  if (typeof res.folder_count === "number" && res.folder_count > 0) {
    stats.push(t("tasks.stats.folders", { count: res.folder_count }));
  }
  if (typeof res.indexed_containers === "number") {
    stats.push(t("tasks.stats.containers", { count: res.indexed_containers }));
  }
  if (typeof res.reused_containers === "number" && res.reused_containers > 0) {
    stats.push(t("tasks.stats.reusedContainers", { count: res.reused_containers }));
  }
  if (typeof res.logical_asset_count === "number") {
    stats.push(t("tasks.stats.logicalAssets", { count: res.logical_asset_count }));
  }
  if (typeof res.failed_containers === "number" && res.failed_containers > 0) {
    stats.push(t("tasks.stats.failedContainers", { count: res.failed_containers }));
  }
  if (typeof res.exported_files === "number") {
    stats.push(t("tasks.stats.exportedFiles", { count: res.exported_files }));
  }
  return stats;
}
