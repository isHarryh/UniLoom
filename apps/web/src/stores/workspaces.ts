import { defineStore } from "pinia";
import { ref } from "vue";
import {
  type AddMountInput,
  apiClient,
  type IndexSnapshotInput,
  type IndexSnapshotResult,
  type MountConfig,
  type OpenWorkspaceInput,
  type ScanWorkspaceInput,
  type ScanWorkspaceResult,
  type SetWorkspacePluginInput,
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
      detailRequestId++;
      currentWorkspace.value = null;
      currentSnapshots.value = [];
      loadingDetail.value = false;
      detailState.value = "idle";
    }
  }

  async function loadWorkspaceDetail(workspaceId: string, silent: boolean): Promise<WorkspaceSummary | null> {
    const requestId = ++detailRequestId;
    if (!silent) {
      loadingDetail.value = true;
      detailState.value = "loading";
    }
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
      if (requestId === detailRequestId && !silent) {
        currentWorkspace.value = null;
        currentSnapshots.value = [];
        detailState.value = "error";
      }
      if (!silent) {
        throw error;
      }
      return null;
    } finally {
      if (requestId === detailRequestId) {
        loadingDetail.value = false;
      }
    }
  }

  async function fetchWorkspaceDetail(workspaceId: string): Promise<WorkspaceSummary | null> {
    return loadWorkspaceDetail(workspaceId, false);
  }

  async function refreshWorkspaceQuietly(workspaceId: string): Promise<void> {
    if (currentWorkspace.value?.id === workspaceId) {
      await loadWorkspaceDetail(workspaceId, true);
      return;
    }

    try {
      const listRes = await apiClient.GET("/api/v1/workspaces");
      if (listRes.response.ok && listRes.data !== undefined) {
        workspaces.value = listRes.data;
      }
    } catch {
      // Keep the existing list intact on transient background refresh errors.
    }
  }

  async function addMount(workspaceId: string, input: AddMountInput): Promise<MountConfig> {
    const result = await apiClient.POST("/api/v1/workspaces/{workspace_id}/mounts", {
      params: { path: { workspace_id: workspaceId } },
      body: input,
    });
    const created = unwrapApiResponse(result);
    await refreshWorkspaceQuietly(workspaceId);
    return created;
  }

  async function removeMount(workspaceId: string, mountId: string): Promise<void> {
    const result = await apiClient.DELETE("/api/v1/workspaces/{workspace_id}/mounts/{mount_id}", {
      params: { path: { workspace_id: workspaceId, mount_id: mountId } },
    });
    unwrapApiResponse(result);
    await refreshWorkspaceQuietly(workspaceId);
  }

  async function scanWorkspace(workspaceId: string, input: ScanWorkspaceInput): Promise<ScanWorkspaceResult> {
    const result = await apiClient.POST("/api/v1/workspaces/{workspace_id}/snapshots/scan", {
      params: { path: { workspace_id: workspaceId } },
      body: input,
    });
    return unwrapApiResponse(result);
  }

  async function indexSnapshot(workspaceId: string, input?: IndexSnapshotInput): Promise<IndexSnapshotResult> {
    const result = await apiClient.POST("/api/v1/workspaces/{workspace_id}/snapshots/index", {
      params: { path: { workspace_id: workspaceId } },
      body: input ?? {},
    });
    return unwrapApiResponse(result);
  }

  async function activateSnapshot(workspaceId: string, snapshotId: string): Promise<SnapshotRecord> {
    const result = await apiClient.POST("/api/v1/workspaces/{workspace_id}/snapshots/{snapshot_id}/activate", {
      params: { path: { workspace_id: workspaceId, snapshot_id: snapshotId } },
    });
    const activated = unwrapApiResponse(result);
    await refreshWorkspaceQuietly(workspaceId);
    return activated;
  }

  async function setWorkspacePlugin(workspaceId: string, input: SetWorkspacePluginInput): Promise<WorkspaceSummary> {
    const result = await apiClient.PUT("/api/v1/workspaces/{workspace_id}/plugins/bind", {
      params: { path: { workspace_id: workspaceId } },
      body: input,
    });
    const updated = unwrapApiResponse(result);
    upsertWorkspace(updated);
    if (currentWorkspace.value?.id === workspaceId) {
      currentWorkspace.value = updated;
    }
    return updated;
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
    refreshWorkspaceQuietly,
    addMount,
    removeMount,
    scanWorkspace,
    indexSnapshot,
    activateSnapshot,
    setWorkspacePlugin,
  };
});
