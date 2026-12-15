import { defineStore } from "pinia";
import { ref } from "vue";
import {
  apiClient,
  type PaginatedVfsNodes,
  unwrapApiResponse,
  type VfsNodeItem,
  type VfsSearchField,
  type VfsTreeNode,
} from "@/api/client";

interface VfsTreeQueryParams {
  snapshot_id?: string | null;
  path?: string;
}

interface VfsListQueryParams {
  snapshot_id?: string | null;
  path?: string;
  offset?: number;
  limit?: number;
}

interface VfsSearchQueryParams {
  snapshot_id?: string | null;
  query: string;
  field?: VfsSearchField;
  offset?: number;
  limit?: number;
}

export const useVfsStore = defineStore("vfs", () => {
  const items = ref<VfsNodeItem[]>([]);
  const total = ref(0);
  const loadingList = ref(false);

  let listRequestId = 0;

  function resetList(): void {
    listRequestId++;
    items.value = [];
    total.value = 0;
    loadingList.value = false;
  }

  async function runListRequest(
    executor: () => Promise<{ data?: PaginatedVfsNodes; error?: unknown; response: Response }>,
  ): Promise<PaginatedVfsNodes | null> {
    const requestId = ++listRequestId;
    loadingList.value = true;
    try {
      const result = await executor();
      if (requestId !== listRequestId) {
        return null;
      }
      const page = unwrapApiResponse(result);
      items.value = page.items;
      total.value = page.total;
      return page;
    } catch (error) {
      if (requestId !== listRequestId) {
        return null;
      }
      throw error;
    } finally {
      if (requestId === listRequestId) {
        loadingList.value = false;
      }
    }
  }

  async function fetchTree(workspaceId: string, params: VfsTreeQueryParams = {}): Promise<VfsTreeNode[]> {
    const result = await apiClient.GET("/api/v1/workspaces/{workspace_id}/vfs/tree", {
      params: {
        path: { workspace_id: workspaceId },
        query: {
          snapshot_id: params.snapshot_id ?? undefined,
          path: params.path ?? "",
        },
      },
    });
    return unwrapApiResponse(result);
  }

  function fetchList(workspaceId: string, params: VfsListQueryParams = {}): Promise<PaginatedVfsNodes | null> {
    return runListRequest(() =>
      apiClient.GET("/api/v1/workspaces/{workspace_id}/vfs/list", {
        params: {
          path: { workspace_id: workspaceId },
          query: {
            snapshot_id: params.snapshot_id ?? undefined,
            path: params.path ?? "",
            offset: params.offset ?? 0,
            limit: params.limit ?? 50,
          },
        },
      }),
    );
  }

  function searchEntries(workspaceId: string, params: VfsSearchQueryParams): Promise<PaginatedVfsNodes | null> {
    return runListRequest(() =>
      apiClient.GET("/api/v1/workspaces/{workspace_id}/vfs/search", {
        params: {
          path: { workspace_id: workspaceId },
          query: {
            snapshot_id: params.snapshot_id ?? undefined,
            query: params.query,
            field: params.field ?? "path",
            offset: params.offset ?? 0,
            limit: params.limit ?? 50,
          },
        },
      }),
    );
  }

  return {
    items,
    total,
    loadingList,
    resetList,
    fetchTree,
    fetchList,
    searchEntries,
  };
});
