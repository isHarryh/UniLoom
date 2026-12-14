import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type WorkspaceSummary = components["schemas"]["WorkspaceSummary"];
export type OpenWorkspaceInput = components["schemas"]["OpenWorkspaceInput"];
export type AddMountInput = components["schemas"]["AddMountInput"];
export type MountConfig = components["schemas"]["MountConfig"];
export type SnapshotRecord = components["schemas"]["SnapshotRecord"];
export type ScanWorkspaceInput = components["schemas"]["ScanWorkspaceInput"];
export type ScanWorkspaceResult = components["schemas"]["ScanWorkspaceResult"];
export type IndexSnapshotInput = components["schemas"]["IndexSnapshotInput"];
export type IndexSnapshotResult = components["schemas"]["IndexSnapshotResult"];
export type JobInfo = components["schemas"]["JobInfo"];
export type JobStatus = components["schemas"]["JobStatus"];

type JobEventKind = "started" | "progress" | "warning" | "completed" | "failed" | "cancelled";

export interface EventsSnapshotPayload {
  status: "ok";
  jobs: JobInfo[];
  timestamp: string;
}

export interface JobUpdatePayload {
  event_kind: JobEventKind;
  job: JobInfo;
  warning?: string | null;
  timestamp: string;
}

export interface JobsCleanedPayload {
  removed_ids: string[];
  timestamp: string;
}

interface UniLoomErrorPayload {
  code?: unknown;
  message?: unknown;
  detail?: unknown;
}

class ApiRequestError extends Error {
  readonly code: string | undefined;

  constructor(message: string, code?: string) {
    super(message);
    this.name = "ApiRequestError";
    this.code = code;
  }
}

export const apiClient = createClient<paths>({
  baseUrl: "",
});

export function extractErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    const base = error.message || fallback;
    return error.code ? `[${error.code}] ${base}` : base;
  }
  if (error instanceof Error && error.message) {
    return error.message;
  }
  return fallback;
}

export function unwrapApiResponse<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.data !== undefined && result.response.ok) {
    return result.data;
  }

  const payload = result.error as UniLoomErrorPayload | undefined;
  if (payload && typeof payload === "object") {
    const code = typeof payload.code === "string" && payload.code.length > 0 ? payload.code : undefined;
    if (typeof payload.message === "string" && payload.message.length > 0) {
      throw new ApiRequestError(payload.message, code);
    }
    if (typeof payload.detail === "string" && payload.detail.length > 0) {
      throw new ApiRequestError(payload.detail, code);
    }
    if (Array.isArray(payload.detail) && payload.detail.length > 0) {
      const first = payload.detail[0] as { msg?: unknown } | undefined;
      if (typeof first?.msg === "string" && first.msg.length > 0) {
        throw new ApiRequestError(first.msg, code);
      }
    }
    throw new ApiRequestError("", code);
  }

  throw new ApiRequestError("");
}
