import { defineStore } from "pinia";
import { ref } from "vue";
import { apiClient, type PluginInfo, type ProbeResult, unwrapApiResponse } from "@/api/client";

export const usePluginsStore = defineStore("plugins", () => {
  const plugins = ref<PluginInfo[]>([]);
  const loaded = ref(false);
  const loading = ref(false);

  let fetchRequestId = 0;

  async function fetchPlugins(force = false): Promise<PluginInfo[]> {
    if (!force && loaded.value) {
      return plugins.value;
    }

    const requestId = ++fetchRequestId;
    loading.value = true;

    try {
      const result = await apiClient.GET("/api/v1/plugins");
      const data = unwrapApiResponse(result);
      if (requestId !== fetchRequestId) {
        return plugins.value;
      }
      plugins.value = data;
      loaded.value = true;
      return data;
    } finally {
      if (requestId === fetchRequestId) {
        loading.value = false;
      }
    }
  }

  function getPluginById(pluginId: string | null | undefined): PluginInfo | null {
    if (!pluginId) {
      return null;
    }
    return plugins.value.find((item) => item.plugin_id === pluginId) ?? null;
  }

  function isPluginMissing(pluginId: string | null | undefined): boolean {
    if (!pluginId || !loaded.value) {
      return false;
    }
    return getPluginById(pluginId) === null;
  }

  function resolvePipelineLabel(pluginId: string | null | undefined, builtInLabel: string): string {
    if (!pluginId) {
      return builtInLabel;
    }
    return getPluginById(pluginId)?.display_name ?? pluginId;
  }

  async function probeWorkspace(workspaceId: string): Promise<ProbeResult[]> {
    const result = await apiClient.POST("/api/v1/workspaces/{workspace_id}/plugins/probe", {
      params: { path: { workspace_id: workspaceId } },
    });
    return unwrapApiResponse(result);
  }

  return {
    plugins,
    loaded,
    loading,
    fetchPlugins,
    getPluginById,
    isPluginMissing,
    resolvePipelineLabel,
    probeWorkspace,
  };
});
