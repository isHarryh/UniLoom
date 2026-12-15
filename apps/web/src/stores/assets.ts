import { defineStore } from "pinia";
import { ref } from "vue";
import {
  apiClient,
  type ExportAssetsInput,
  type ExportAssetsResult,
  type LogicalAssetDetail,
  type LogicalAssetRecord,
  type LogicalAssetType,
  type PaginatedLogicalAssets,
  unwrapApiResponse,
} from "@/api/client";

interface LogicalAssetQueryParams {
  snapshot_id?: string | null;
  asset_type?: LogicalAssetType | null;
  query?: string;
  offset?: number;
  limit?: number;
}

export const useAssetsStore = defineStore("assets", () => {
  const items = ref<LogicalAssetRecord[]>([]);
  const total = ref(0);
  const loadingList = ref(false);

  const selectedDetail = ref<LogicalAssetDetail | null>(null);
  const loadingDetail = ref(false);

  let listRequestId = 0;
  let detailRequestId = 0;

  function clearSelectedDetail(): void {
    detailRequestId++;
    selectedDetail.value = null;
    loadingDetail.value = false;
  }

  function resetAll(): void {
    listRequestId++;
    items.value = [];
    total.value = 0;
    loadingList.value = false;
    clearSelectedDetail();
  }

  async function fetchLogicalAssets(
    workspaceId: string,
    params: LogicalAssetQueryParams,
  ): Promise<PaginatedLogicalAssets | null> {
    const requestId = ++listRequestId;
    loadingList.value = true;
    try {
      const result = await apiClient.GET("/api/v1/workspaces/{workspace_id}/assets", {
        params: {
          path: { workspace_id: workspaceId },
          query: {
            snapshot_id: params.snapshot_id ?? undefined,
            asset_type: params.asset_type ?? undefined,
            query: params.query ?? "",
            offset: params.offset ?? 0,
            limit: params.limit ?? 50,
          },
        },
      });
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

  async function fetchLogicalAssetDetail(workspaceId: string, assetId: number): Promise<LogicalAssetDetail | null> {
    const requestId = ++detailRequestId;
    selectedDetail.value = null;
    loadingDetail.value = true;
    try {
      const result = await apiClient.GET("/api/v1/workspaces/{workspace_id}/assets/{asset_id}", {
        params: {
          path: { workspace_id: workspaceId, asset_id: assetId },
        },
      });
      if (requestId !== detailRequestId) {
        return null;
      }
      const detail = unwrapApiResponse(result);
      selectedDetail.value = detail;
      return detail;
    } catch (error) {
      if (requestId !== detailRequestId) {
        return null;
      }
      throw error;
    } finally {
      if (requestId === detailRequestId) {
        loadingDetail.value = false;
      }
    }
  }

  async function startExportJob(workspaceId: string, input: ExportAssetsInput): Promise<ExportAssetsResult> {
    const result = await apiClient.POST("/api/v1/workspaces/{workspace_id}/exports", {
      params: { path: { workspace_id: workspaceId } },
      body: input,
    });
    return unwrapApiResponse(result);
  }

  return {
    items,
    total,
    loadingList,
    selectedDetail,
    loadingDetail,
    clearSelectedDetail,
    resetAll,
    fetchLogicalAssets,
    fetchLogicalAssetDetail,
    startExportJob,
  };
});
