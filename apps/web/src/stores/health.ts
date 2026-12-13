import { defineStore } from "pinia";
import { ref } from "vue";
import { apiClient } from "@/api/client";

export type HealthState = "checking" | "online" | "offline";

const DEFAULT_POLL_INTERVAL_MS = 5000;

export const useHealthStore = defineStore("health", () => {
  const status = ref<HealthState>("checking");
  const checking = ref(false);

  let pollTimer: number | null = null;
  let inFlight = false;

  async function checkHealth(options: { silent?: boolean } = {}): Promise<boolean> {
    if (inFlight) {
      return status.value === "online";
    }
    inFlight = true;
    const silent = options.silent ?? false;
    if (!silent) {
      checking.value = true;
      status.value = "checking";
    }

    try {
      const result = await apiClient.GET("/health");
      if (result.response.ok && result.data?.status === "ok") {
        status.value = "online";
        return true;
      }
      status.value = "offline";
      return false;
    } catch {
      status.value = "offline";
      return false;
    } finally {
      inFlight = false;
      if (!silent) {
        checking.value = false;
      }
    }
  }

  function startPolling(intervalMs = DEFAULT_POLL_INTERVAL_MS): void {
    stopPolling();
    void checkHealth();
    pollTimer = window.setInterval(() => {
      void checkHealth({ silent: true });
    }, intervalMs);
  }

  function stopPolling(): void {
    if (pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  return {
    status,
    checking,
    checkHealth,
    startPolling,
    stopPolling,
  };
});
