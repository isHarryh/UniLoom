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
export type LogicalAssetType = components["schemas"]["LogicalAssetType"];
export type LogicalAssetRecord = components["schemas"]["LogicalAssetRecord"];
export type LogicalAssetDetail = components["schemas"]["LogicalAssetDetail"];
export type PaginatedLogicalAssets = components["schemas"]["PaginatedResult_LogicalAssetRecord_"];
export type ExportAssetsInput = components["schemas"]["ExportAssetsInput"];
export type ExportAssetsResult = components["schemas"]["ExportAssetsResult"];
export type VfsNodeItem = components["schemas"]["VfsNodeItem"];
export type VfsTreeNode = components["schemas"]["VfsTreeNode"];
export type VfsSearchField = components["schemas"]["VfsSearchField"];
export type PaginatedVfsNodes = components["schemas"]["PaginatedResult_VfsNodeItem_"];
export type ContainerStatus = components["schemas"]["ContainerStatus"];
export type ContainerType = components["schemas"]["ContainerType"];
export type ContainerRecord = components["schemas"]["ContainerRecord"];
export type PaginatedContainers = components["schemas"]["PaginatedResult_ContainerRecord_"];
export type AssetObjectRecord = components["schemas"]["AssetObjectRecord"];
export type PaginatedAssetObjects = components["schemas"]["PaginatedResult_AssetObjectRecord_"];
export type ObjectClassSummary = components["schemas"]["ObjectClassSummary"];
export type ObjectDependencyEdge = components["schemas"]["ObjectDependencyEdge"];
export type ObjectDependenciesResult = components["schemas"]["ObjectDependenciesResult"];
export type JobInfo = components["schemas"]["JobInfo"];
export type JobStatus = components["schemas"]["JobStatus"];
export type PluginInfo = components["schemas"]["PluginInfo"];
export type ProbeResult = components["schemas"]["ProbeResult"];
export type SetWorkspacePluginInput = components["schemas"]["SetWorkspacePluginInput"];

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

export function getAssetPreviewUrl(workspaceId: string, assetId: number): string {
  return `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/assets/${assetId}/preview`;
}

function buildApiErrorFromPayload(payload: unknown, status?: number): ApiRequestError {
  const statusFallback = status ? `HTTP ${status}` : "";
  if (payload && typeof payload === "object") {
    const typed = payload as UniLoomErrorPayload;
    const code = typeof typed.code === "string" && typed.code.length > 0 ? typed.code : undefined;
    if (typeof typed.message === "string" && typed.message.length > 0) {
      return new ApiRequestError(typed.message, code);
    }
    if (typeof typed.detail === "string" && typed.detail.length > 0) {
      return new ApiRequestError(typed.detail, code);
    }
    if (Array.isArray(typed.detail) && typed.detail.length > 0) {
      const first = typed.detail[0] as { msg?: unknown } | undefined;
      if (typeof first?.msg === "string" && first.msg.length > 0) {
        return new ApiRequestError(first.msg, code);
      }
    }
    return new ApiRequestError(statusFallback, code);
  }
  return new ApiRequestError(statusFallback);
}

export async function parseErrorResponse(response: Response): Promise<ApiRequestError> {
  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    try {
      const payload: unknown = await response.json();
      return buildApiErrorFromPayload(payload, response.status);
    } catch {
      return new ApiRequestError(`HTTP ${response.status}`);
    }
  }
  return new ApiRequestError(`HTTP ${response.status}`);
}

export function unwrapApiResponse<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.data !== undefined && result.response.ok) {
    return result.data;
  }
  throw buildApiErrorFromPayload(result.error, result.response.status);
}
