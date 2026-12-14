import { ElMessage } from "element-plus";
import { defineStore } from "pinia";
import { computed, onScopeDispose, ref } from "vue";
import {
  apiClient,
  type EventsSnapshotPayload,
  type JobInfo,
  type JobStatus,
  type JobsCleanedPayload,
  type JobUpdatePayload,
  unwrapApiResponse,
} from "@/api/client";
import { i18n } from "@/i18n";
import { formatJobStats } from "@/utils/format";
import { useWorkspacesStore } from "./workspaces";

export type ConnectionStatus = "connecting" | "online" | "offline";

const EVENTS_ENDPOINT = "/api/v1/events";
const WATCHDOG_CHECK_INTERVAL_MS = 3_000;
const HEARTBEAT_TIMEOUT_MS = 15_000;
const CLOSED_RECONNECT_DELAY_MS = 3_000;

export function isActiveJobStatus(status: JobStatus): boolean {
  return status === "pending" || status === "running";
}

export function isTerminalJobStatus(status: JobStatus): boolean {
  return status === "completed" || status === "failed" || status === "cancelled";
}

function jobNeedsAttention(job: JobInfo): boolean {
  return job.status === "failed" || (job.warnings?.length ?? 0) > 0;
}

export const useRealtimeStore = defineStore("realtime", () => {
  const connectionStatus = ref<ConnectionStatus>("connecting");
  const jobsMap = ref<Record<string, JobInfo>>({});
  const hasUnreadAttention = ref(false);
  const cleaning = ref(false);

  let eventSource: EventSource | null = null;
  let lastActivityAt: number | null = null;
  let watchdogTimer: ReturnType<typeof setInterval> | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

  const jobs = computed<JobInfo[]>(() => {
    return Object.values(jobsMap.value).sort((a, b) => {
      const aActive = isActiveJobStatus(a.status) ? 0 : 1;
      const bActive = isActiveJobStatus(b.status) ? 0 : 1;
      if (aActive !== bActive) {
        return aActive - bActive;
      }
      return b.created_at.localeCompare(a.created_at);
    });
  });

  function isWorkspaceBusy(workspaceId: string): boolean {
    return jobs.value.some((job) => isActiveJobStatus(job.status) && job.workspace_id === workspaceId);
  }

  function activeJobForWorkspace(workspaceId: string): JobInfo | null {
    return jobs.value.find((job) => isActiveJobStatus(job.status) && job.workspace_id === workspaceId) ?? null;
  }

  function clearAttention(): void {
    hasUnreadAttention.value = false;
  }

  function reconcileAttention(): void {
    if (!Object.values(jobsMap.value).some(jobNeedsAttention)) {
      hasUnreadAttention.value = false;
    }
  }

  function markAlive(): void {
    connectionStatus.value = "online";
    lastActivityAt = Date.now();
  }

  function parseEventData<T>(event: Event): T | null {
    const raw = (event as MessageEvent<string>).data;
    if (typeof raw !== "string" || raw.length === 0) {
      return null;
    }
    try {
      return JSON.parse(raw) as T;
    } catch {
      return null;
    }
  }

  function handleSnapshot(event: Event): void {
    const payload = parseEventData<EventsSnapshotPayload>(event);
    if (!payload) {
      return;
    }
    markAlive();

    const previousMap = jobsMap.value;
    const nextMap: Record<string, JobInfo> = {};
    const workspacesToRefresh = new Set<string>();
    let sawNewAttention = false;

    for (const job of payload.jobs) {
      nextMap[job.id] = job;
      const prev = previousMap[job.id];
      if (prev && !isTerminalJobStatus(prev.status)) {
        if (job.status === "completed" && job.workspace_id) {
          workspacesToRefresh.add(job.workspace_id);
        }
        if (jobNeedsAttention(job) && !jobNeedsAttention(prev)) {
          sawNewAttention = true;
        }
      }
    }

    jobsMap.value = nextMap;
    if (sawNewAttention) {
      hasUnreadAttention.value = true;
    } else {
      reconcileAttention();
    }

    if (workspacesToRefresh.size > 0) {
      const workspacesStore = useWorkspacesStore();
      for (const workspaceId of workspacesToRefresh) {
        void workspacesStore.refreshWorkspaceQuietly(workspaceId);
      }
    }
  }

  function handleJobUpdate(event: Event): void {
    const payload = parseEventData<JobUpdatePayload>(event);
    if (!payload) {
      return;
    }
    markAlive();

    const incoming = payload.job;
    const previous = jobsMap.value[incoming.id];
    const wasTerminal = previous ? isTerminalJobStatus(previous.status) : false;
    const nowTerminal = isTerminalJobStatus(incoming.status);

    jobsMap.value = {
      ...jobsMap.value,
      [incoming.id]: incoming,
    };

    if (payload.event_kind === "warning") {
      hasUnreadAttention.value = true;
    }

    if (!wasTerminal && nowTerminal) {
      const t = i18n.global.t;
      if (incoming.status === "completed") {
        if (incoming.workspace_id) {
          void useWorkspacesStore().refreshWorkspaceQuietly(incoming.workspace_id);
        }
        const summary = formatJobStats(incoming, t).join(" · ");
        ElMessage.success(
          summary
            ? t("tasks.completedToastWithSummary", { title: incoming.title, summary })
            : t("tasks.completedToast", { title: incoming.title }),
        );
      } else if (incoming.status === "failed") {
        hasUnreadAttention.value = true;
        ElMessage.error(
          t("tasks.failedToast", {
            title: incoming.title,
            error: incoming.error || t("common.unknownError"),
          }),
        );
      }
    }
  }

  function handleJobsCleaned(event: Event): void {
    const payload = parseEventData<JobsCleanedPayload>(event);
    if (!payload) {
      return;
    }
    markAlive();
    if (payload.removed_ids.length === 0) {
      return;
    }
    const nextMap = { ...jobsMap.value };
    for (const id of payload.removed_ids) {
      delete nextMap[id];
    }
    jobsMap.value = nextMap;
    reconcileAttention();
  }

  function clearTimers(): void {
    if (watchdogTimer !== null) {
      clearInterval(watchdogTimer);
      watchdogTimer = null;
    }
    if (reconnectTimer !== null) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
  }

  function disconnect(): void {
    clearTimers();
    lastActivityAt = null;
    if (eventSource !== null) {
      eventSource.close();
      eventSource = null;
    }
  }

  function scheduleReconnect(): void {
    if (reconnectTimer !== null) {
      return;
    }
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      connect();
    }, CLOSED_RECONNECT_DELAY_MS);
  }

  function connect(): void {
    if (eventSource !== null) {
      return;
    }
    connectionStatus.value = "connecting";
    lastActivityAt = Date.now();
    const source = new EventSource(EVENTS_ENDPOINT);
    eventSource = source;

    const guard = (handler: (event: Event) => void) => (event: Event) => {
      if (eventSource === source) {
        handler(event);
      }
    };

    source.addEventListener("snapshot", guard(handleSnapshot));
    source.addEventListener("heartbeat", guard(markAlive));
    source.addEventListener("job_update", guard(handleJobUpdate));
    source.addEventListener("jobs_cleaned", guard(handleJobsCleaned));
    source.onerror = () => {
      if (eventSource !== source) {
        return;
      }
      connectionStatus.value = "offline";
      if (source.readyState === EventSource.CLOSED) {
        source.close();
        eventSource = null;
        scheduleReconnect();
      }
    };

    if (watchdogTimer === null) {
      watchdogTimer = setInterval(() => {
        if (
          connectionStatus.value !== "offline" &&
          lastActivityAt !== null &&
          Date.now() - lastActivityAt > HEARTBEAT_TIMEOUT_MS
        ) {
          connectionStatus.value = "offline";
          reconnect();
        }
      }, WATCHDOG_CHECK_INTERVAL_MS);
    }
  }

  function reconnect(): void {
    disconnect();
    connect();
  }

  async function cleanupFinishedJobs(): Promise<number> {
    cleaning.value = true;
    try {
      const result = await apiClient.POST("/api/v1/jobs/cleanup");
      return unwrapApiResponse(result).removed;
    } finally {
      cleaning.value = false;
    }
  }

  onScopeDispose(() => {
    disconnect();
  });

  return {
    connectionStatus,
    jobs,
    hasUnreadAttention,
    cleaning,
    isWorkspaceBusy,
    activeJobForWorkspace,
    clearAttention,
    connect,
    disconnect,
    reconnect,
    cleanupFinishedJobs,
  };
});
