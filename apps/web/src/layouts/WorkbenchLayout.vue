<script setup lang="ts">
import { Box, Connection, FolderOpened, Monitor, Moon, Odometer, Sunny } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { storeToRefs } from "pinia";
import { computed, onMounted, onUnmounted } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { extractErrorMessage } from "@/api/client";
import FloatingTaskDock, { type FloatingTaskItem } from "@/components/FloatingTaskDock.vue";
import { type ThemeMode, usePreferencesStore } from "@/stores/preferences";
import { useRealtimeStore } from "@/stores/realtime";
import { useWorkspacesStore } from "@/stores/workspaces";
import { formatDateTime, formatJobProgressMeta, formatJobStats } from "@/utils/format";

const { t, locale } = useI18n();
const route = useRoute();

const preferences = usePreferencesStore();
const realtimeStore = useRealtimeStore();
const workspacesStore = useWorkspacesStore();

const { locale: activeLocale, themeMode } = storeToRefs(preferences);
const { connectionStatus, jobs, hasUnreadAttention, cleaning } = storeToRefs(realtimeStore);
const { currentWorkspace, workspaces } = storeToRefs(workspacesStore);

const activeWorkspaceId = computed<string | null>(() => {
  const param = route.params.workspaceId;
  return typeof param === "string" && param.length > 0 ? param : null;
});

const activeWorkspaceName = computed<string>(() => {
  if (!activeWorkspaceId.value) {
    return "";
  }
  if (currentWorkspace.value?.id === activeWorkspaceId.value) {
    return currentWorkspace.value.name;
  }
  const found = workspaces.value.find((item) => item.id === activeWorkspaceId.value);
  return found?.name ?? activeWorkspaceId.value;
});

const activeMenu = computed<string>(() => route.path);

const connectionTagType = computed<"success" | "danger" | "info">(() => {
  if (connectionStatus.value === "online") {
    return "success";
  }
  if (connectionStatus.value === "offline") {
    return "danger";
  }
  return "info";
});

const connectionLabel = computed<string>(() => {
  if (connectionStatus.value === "online") {
    return t("header.backendOnline");
  }
  if (connectionStatus.value === "offline") {
    return t("header.backendOffline");
  }
  return t("header.backendConnecting");
});

const themeOptions = computed<Array<{ value: ThemeMode; label: string }>>(() => [
  { value: "system", label: t("header.theme.system") },
  { value: "light", label: t("header.theme.light") },
  { value: "dark", label: t("header.theme.dark") },
]);

const dockTasks = computed<FloatingTaskItem[]>(() =>
  jobs.value.map((job) => ({
    id: job.id,
    title: job.title,
    status: job.status,
    message: job.message,
    progressPercent: job.progress_percent ?? null,
    progressMeta: formatJobProgressMeta(job, t),
    stats: formatJobStats(job, t),
    warnings: job.warnings ?? [],
    error: job.error ?? null,
    timeLabel: formatDateTime(job.finished_at ?? job.started_at ?? job.created_at, locale.value, "short"),
  })),
);

async function handleCleanupJobs(): Promise<void> {
  try {
    const removed = await realtimeStore.cleanupFinishedJobs();
    if (removed > 0) {
      ElMessage.success(t("tasks.cleanedToast", { count: removed }));
    }
  } catch (error) {
    ElMessage.error(extractErrorMessage(error, t("common.unknownError")));
  }
}

onMounted(() => {
  realtimeStore.connect();
});

onUnmounted(() => {
  realtimeStore.disconnect();
});
</script>

<template>
  <el-container class="h-full">
    <el-aside
      width="240px"
      class="flex flex-col border-r border-[var(--el-border-color-light)] bg-[var(--el-bg-color)]"
    >
      <router-link
        :to="{ name: 'workspaces' }"
        class="flex h-[60px] items-center gap-3 border-b border-[var(--el-border-color-light)] px-4 no-underline"
      >
        <el-icon :size="24" color="var(--el-color-primary)">
          <Box />
        </el-icon>
        <div class="min-w-0">
          <div class="truncate text-base font-semibold text-[var(--el-text-color-primary)]">
            {{ t("app.brand") }}
          </div>
          <div class="truncate text-xs text-[var(--el-text-color-secondary)]">
            {{ t("app.subtitle") }}
          </div>
        </div>
      </router-link>

      <el-menu :default-active="activeMenu" router class="flex-1 border-r-0!">
        <el-menu-item index="/">
          <el-icon><FolderOpened /></el-icon>
          <span>{{ t("nav.workspaces") }}</span>
        </el-menu-item>

        <el-menu-item-group v-if="activeWorkspaceId" :title="activeWorkspaceName">
          <el-menu-item :index="`/workspaces/${activeWorkspaceId}`">
            <el-icon><Odometer /></el-icon>
            <span>{{ t("nav.overview") }}</span>
          </el-menu-item>
        </el-menu-item-group>
      </el-menu>
    </el-aside>

    <el-container direction="vertical" class="min-w-0">
      <el-header
        class="flex items-center justify-between gap-3 border-b border-[var(--el-border-color-light)] bg-[var(--el-bg-color)] px-6!"
      >
        <div class="min-w-0 flex-1 overflow-hidden">
          <el-breadcrumb separator="/" class="whitespace-nowrap">
            <el-breadcrumb-item :to="{ name: 'workspaces' }">
              {{ t("nav.workspaces") }}
            </el-breadcrumb-item>
            <el-breadcrumb-item v-if="activeWorkspaceId">
              {{ activeWorkspaceName }}
            </el-breadcrumb-item>
          </el-breadcrumb>
        </div>

        <div class="flex shrink-0 items-center gap-3">
          <el-tooltip :content="t('header.reconnectEvents')" placement="bottom">
            <el-button
              text
              size="small"
              :loading="connectionStatus === 'connecting'"
              @click="realtimeStore.reconnect()"
            >
              <el-tag :type="connectionTagType" effect="light" round>
                <span class="inline-flex items-center gap-1">
                  <el-icon><Connection /></el-icon>
                  {{ connectionLabel }}
                </span>
              </el-tag>
            </el-button>
          </el-tooltip>

          <el-dropdown trigger="click" @command="preferences.setLocale">
            <el-button size="small" plain>
              <el-icon class="mr-1">
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.8"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  aria-hidden="true"
                >
                  <path d="m5 8 6 6" />
                  <path d="m4 14 6-6 2-3" />
                  <path d="M2 5h12" />
                  <path d="M7 2h1" />
                  <path d="m22 22-5-10-5 10" />
                  <path d="M14 18h6" />
                </svg>
              </el-icon>
              {{ activeLocale === "zh-CN" ? "中文" : "English" }}
            </el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="zh-CN" :disabled="activeLocale === 'zh-CN'"> 中文 (简体) </el-dropdown-item>
                <el-dropdown-item command="en-US" :disabled="activeLocale === 'en-US'"> English </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>

          <el-dropdown trigger="click" @command="preferences.setThemeMode">
            <el-button size="small" plain>
              <el-icon class="mr-1">
                <Sunny v-if="themeMode === 'light'" />
                <Moon v-else-if="themeMode === 'dark'" />
                <Monitor v-else />
              </el-icon>
              {{ t(`header.theme.${themeMode}`) }}
            </el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item
                  v-for="item in themeOptions"
                  :key="item.value"
                  :command="item.value"
                  :disabled="themeMode === item.value"
                >
                  {{ item.label }}
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </el-header>

      <el-main class="overflow-y-auto bg-[var(--el-bg-color-page)] p-6! pb-20!">
        <router-view />
      </el-main>
    </el-container>

    <FloatingTaskDock
      :tasks="dockTasks"
      :has-attention="hasUnreadAttention"
      :cleaning="cleaning"
      @cleanup="handleCleanupJobs"
      @open="realtimeStore.clearAttention()"
    />
  </el-container>
</template>
