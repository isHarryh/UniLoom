import { defineStore } from "pinia";
import { ref } from "vue";
import {
  type AssetObjectRecord,
  apiClient,
  type ContainerRecord,
  type ContainerStatus,
  type ContainerType,
  type ObjectClassSummary,
  type ObjectDependenciesResult,
  type PaginatedAssetObjects,
  type PaginatedContainers,
  unwrapApiResponse,
} from "@/api/client";

interface FetchContainersParams {
  snapshotId?: string;
  status?: ContainerStatus;
  containerType?: ContainerType;
  query?: string;
  offset?: number;
  limit?: number;
}

interface FetchObjectsParams {
  snapshotId?: string;
  containerId?: number;
  className?: string;
  query?: string;
  offset?: number;
  limit?: number;
}

interface FetchObjectClassesParams {
  snapshotId?: string;
  containerId?: number;
}

export const useInspectorStore = defineStore("inspector", () => {
  const containers = ref<ContainerRecord[]>([]);
  const containersTotal = ref<number>(0);
  const loadingContainers = ref<boolean>(false);

  const objects = ref<AssetObjectRecord[]>([]);
  const objectsTotal = ref<number>(0);
  const loadingObjects = ref<boolean>(false);

  const objectClasses = ref<ObjectClassSummary[]>([]);
  const loadingClasses = ref<boolean>(false);

  const containerClasses = ref<ObjectClassSummary[]>([]);
  const loadingContainerClasses = ref<boolean>(false);

  const activeDependencies = ref<ObjectDependenciesResult | null>(null);
  const loadingDependencies = ref<boolean>(false);

  let containersRequestId = 0;
  let objectsRequestId = 0;
  const classesRequestState = { id: 0 };
  const containerClassesRequestState = { id: 0 };
  let dependenciesRequestId = 0;

  async function fetchContainers(
    workspaceId: string,
    params: FetchContainersParams = {},
  ): Promise<PaginatedContainers | null> {
    const requestId = ++containersRequestId;
    loadingContainers.value = true;
    try {
      const result = unwrapApiResponse(
        await apiClient.GET("/api/v1/workspaces/{workspace_id}/containers", {
          params: {
            path: { workspace_id: workspaceId },
            query: {
              snapshot_id: params.snapshotId,
              status: params.status,
              container_type: params.containerType,
              query: params.query || undefined,
              offset: params.offset ?? 0,
              limit: params.limit ?? 50,
            },
          },
        }),
      );
      if (requestId !== containersRequestId) {
        return null;
      }
      containers.value = result.items;
      containersTotal.value = result.total;
      return result;
    } finally {
      if (requestId === containersRequestId) {
        loadingContainers.value = false;
      }
    }
  }

  async function fetchObjects(
    workspaceId: string,
    params: FetchObjectsParams = {},
  ): Promise<PaginatedAssetObjects | null> {
    const requestId = ++objectsRequestId;
    loadingObjects.value = true;
    try {
      const result = unwrapApiResponse(
        await apiClient.GET("/api/v1/workspaces/{workspace_id}/objects", {
          params: {
            path: { workspace_id: workspaceId },
            query: {
              snapshot_id: params.snapshotId,
              container_id: params.containerId,
              class_name: params.className || undefined,
              query: params.query || undefined,
              offset: params.offset ?? 0,
              limit: params.limit ?? 50,
            },
          },
        }),
      );
      if (requestId !== objectsRequestId) {
        return null;
      }
      objects.value = result.items;
      objectsTotal.value = result.total;
      return result;
    } finally {
      if (requestId === objectsRequestId) {
        loadingObjects.value = false;
      }
    }
  }

  async function loadClassesInto(
    workspaceId: string,
    params: FetchObjectClassesParams,
    target: typeof objectClasses,
    loadingFlag: typeof loadingClasses,
    counter: { id: number },
  ): Promise<ObjectClassSummary[] | null> {
    const requestId = ++counter.id;
    loadingFlag.value = true;
    try {
      const result = unwrapApiResponse(
        await apiClient.GET("/api/v1/workspaces/{workspace_id}/objects/classes", {
          params: {
            path: { workspace_id: workspaceId },
            query: {
              snapshot_id: params.snapshotId,
              container_id: params.containerId,
            },
          },
        }),
      );
      if (requestId !== counter.id) {
        return null;
      }
      target.value = result;
      return result;
    } finally {
      if (requestId === counter.id) {
        loadingFlag.value = false;
      }
    }
  }

  function fetchObjectClasses(
    workspaceId: string,
    params: FetchObjectClassesParams = {},
  ): Promise<ObjectClassSummary[] | null> {
    return loadClassesInto(workspaceId, params, objectClasses, loadingClasses, classesRequestState);
  }

  function fetchContainerClasses(
    workspaceId: string,
    params: FetchObjectClassesParams = {},
  ): Promise<ObjectClassSummary[] | null> {
    return loadClassesInto(
      workspaceId,
      params,
      containerClasses,
      loadingContainerClasses,
      containerClassesRequestState,
    );
  }

  async function fetchObjectDependencies(
    workspaceId: string,
    objectId: number,
    snapshotId?: string,
  ): Promise<ObjectDependenciesResult | null> {
    const requestId = ++dependenciesRequestId;
    loadingDependencies.value = true;
    try {
      const result = unwrapApiResponse(
        await apiClient.GET("/api/v1/workspaces/{workspace_id}/objects/{object_id}/dependencies", {
          params: {
            path: { workspace_id: workspaceId, object_id: objectId },
            query: { snapshot_id: snapshotId },
          },
        }),
      );
      if (requestId !== dependenciesRequestId) {
        return null;
      }
      activeDependencies.value = result;
      return result;
    } finally {
      if (requestId === dependenciesRequestId) {
        loadingDependencies.value = false;
      }
    }
  }

  function clearContainerClasses(): void {
    containerClassesRequestState.id += 1;
    containerClasses.value = [];
    loadingContainerClasses.value = false;
  }

  function clearActiveObject(): void {
    dependenciesRequestId += 1;
    activeDependencies.value = null;
    loadingDependencies.value = false;
  }

  function resetAll(): void {
    containersRequestId += 1;
    containers.value = [];
    containersTotal.value = 0;
    loadingContainers.value = false;
    clearContainerClasses();

    objectsRequestId += 1;
    classesRequestState.id += 1;
    objects.value = [];
    objectsTotal.value = 0;
    objectClasses.value = [];
    loadingObjects.value = false;
    loadingClasses.value = false;

    clearActiveObject();
  }

  return {
    containers,
    containersTotal,
    loadingContainers,
    objects,
    objectsTotal,
    loadingObjects,
    objectClasses,
    loadingClasses,
    containerClasses,
    loadingContainerClasses,
    activeDependencies,
    loadingDependencies,
    fetchContainers,
    fetchObjects,
    fetchObjectClasses,
    fetchContainerClasses,
    clearContainerClasses,
    fetchObjectDependencies,
    clearActiveObject,
    resetAll,
  };
});
