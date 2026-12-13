import { defineStore } from "pinia";
import { ref } from "vue";
import {
  apiClient,
  type OpenWorkspaceInput,
  type SnapshotRecord,
  unwrapApiResponse,
  type WorkspaceSummary,
} from "@/api/client";
import { usePreferencesStore } from "./preferences";

export type WorkspaceDetailState = "idle" | "loading" | "ready" | "not_found" | "error";

export const useWorkspacesStore = defineStore("workspaces", () => {
  const workspaces = ref<WorkspaceSummary[]>([]);
  const loadingList = ref(false);
  const currentWorkspace = ref<WorkspaceSummary | null>(null);
  const currentSnapshots = ref<SnapshotRecord[]>([]);
  const loadingDetail = ref(false);
  const detailState = ref<WorkspaceDetailState>("idle");

  let detailRequestId = 0;

  function upsertWorkspace(workspace: WorkspaceSummary): void {
    const idx = workspaces.value.findIndex((item) => item.id === workspace.id);
    if (idx >= 0) {
      workspaces.value[idx] = workspace;
    } else {
      workspaces.value.push(workspace);
    }
  }

  async function fetchWorkspaces(): Promise<WorkspaceSummary[]> {
    loadingList.value = true;
    try {
      const result = await apiClient.GET("/api/v1/workspaces");
      const data = unwrapApiResponse(result);
      workspaces.value = data;
      return data;
    } finally {
      loadingList.value = false;
    }
  }

  async function openWorkspace(input: OpenWorkspaceInput): Promise<WorkspaceSummary> {
    const result = await apiClient.POST("/api/v1/workspaces/open", {
      body: input,
    });
    const opened = unwrapApiResponse(result);
    upsertWorkspace(opened);
    usePreferencesStore().recordRecentWorkspace(opened.workspace_dir, opened.name);
    return opened;
  }

  async function closeWorkspace(workspaceId: string): Promise<void> {
    const result = await apiClient.POST("/api/v1/workspaces/{workspace_id}/close", {
      params: { path: { workspace_id: workspaceId } },
    });
    unwrapApiResponse(result);
    workspaces.value = workspaces.value.filter((item) => item.id !== workspaceId);
    if (currentWorkspace.value?.id === workspaceId) {
      currentWorkspace.value = null;
      currentSnapshots.value = [];
      detailState.value = "idle";
    }
  }

  async function fetchWorkspaceDetail(workspaceId: string): Promise<WorkspaceSummary | null> {
    const requestId = ++detailRequestId;
    loadingDetail.value = true;
    detailState.value = "loading";
    try {
      const [wsRes, snapRes] = await Promise.all([
        apiClient.GET("/api/v1/workspaces/{workspace_id}", {
          params: { path: { workspace_id: workspaceId } },
        }),
        apiClient.GET("/api/v1/workspaces/{workspace_id}/snapshots", {
          params: { path: { workspace_id: workspaceId } },
        }),
      ]);

      if (requestId !== detailRequestId) {
        return null;
      }

      if (wsRes.response.status === 404) {
        currentWorkspace.value = null;
        currentSnapshots.value = [];
        workspaces.value = workspaces.value.filter((item) => item.id !== workspaceId);
        detailState.value = "not_found";
        return null;
      }

      const workspace = unwrapApiResponse(wsRes);
      const snapshots = unwrapApiResponse(snapRes);
      currentWorkspace.value = workspace;
      currentSnapshots.value = snapshots;
      detailState.value = "ready";
      upsertWorkspace(workspace);
      return workspace;
    } catch (error) {
      if (requestId === detailRequestId) {
        currentWorkspace.value = null;
        currentSnapshots.value = [];
        detailState.value = "error";
      }
      throw error;
    } finally {
      if (requestId === detailRequestId) {
        loadingDetail.value = false;
      }
    }
  }

  return {
    workspaces,
    loadingList,
    currentWorkspace,
    currentSnapshots,
    loadingDetail,
    detailState,
    fetchWorkspaces,
    openWorkspace,
    closeWorkspace,
    fetchWorkspaceDetail,
  };
});
