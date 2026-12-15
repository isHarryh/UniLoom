<script setup lang="ts">
import {
  Box,
  Collection,
  Connection,
  Cpu,
  Expand,
  Files,
  Fold,
  FolderOpened,
  Monitor,
  Moon,
  Odometer,
  Sunny,
} from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { storeToRefs } from "pinia";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { extractErrorMessage } from "@/api/client";
import FloatingTaskDock, { type FloatingTaskItem } from "@/components/FloatingTaskDock.vue";
import { type ThemeMode, usePreferencesStore } from "@/stores/preferences";
import { useRealtimeStore } from "@/stores/realtime";
import { useWorkspacesStore } from "@/stores/workspaces";
import { formatDateTime, formatJobProgressMeta, formatJobStats } from "@/utils/format";

const SIDEBAR_EXPANDED_WIDTH = 240;
const SIDEBAR_COLLAPSED_WIDTH = 64;
const HOVER_OPEN_DELAY_MS = 150;
const HOVER_CLOSE_DELAY_MS = 80;
const COMPACT_SIDEBAR_QUERY = "(max-width: 1199px)";

const { t, locale } = useI18n();
const route = useRoute();

const preferences = usePreferencesStore();
const realtimeStore = useRealtimeStore();
const workspacesStore = useWorkspacesStore();

const { locale: activeLocale, themeMode, sidebarMode } = storeToRefs(preferences);
const { connectionStatus, jobs, hasUnreadAttention, cleaning } = storeToRefs(realtimeStore);
const { currentWorkspace, workspaces } = storeToRefs(workspacesStore);

const compactMedia = window.matchMedia(COMPACT_SIDEBAR_QUERY);
const isCompactViewport = ref<boolean>(compactMedia.matches);
const isHoverExpanded = ref<boolean>(false);

let hoverTimer: ReturnType<typeof setTimeout> | null = null;

const isDenseWorkbench = computed<boolean>(() => Boolean(route.meta.denseWorkbench));

const isPinnedCollapsed = computed<boolean>(() => {
  if (isCompactViewport.value) {
    return true;
  }
  if (sidebarMode.value === "collapsed") {
    return true;
  }
  if (sidebarMode.value === "expanded") {
    return false;
  }
  return isDenseWorkbench.value;
});

const isOverlayExpanded = computed<boolean>(() => isPinnedCollapsed.value && isHoverExpanded.value);
const isMenuCollapsed = computed<boolean>(() => isPinnedCollapsed.value && !isHoverExpanded.value);
const asideSpacerWidth = computed<string>(() =>
  isPinnedCollapsed.value ? `${SIDEBAR_COLLAPSED_WIDTH}px` : `${SIDEBAR_EXPANDED_WIDTH}px`,
);
const asidePanelWidth = computed<string>(() =>
  isMenuCollapsed.value ? `${SIDEBAR_COLLAPSED_WIDTH}px` : `${SIDEBAR_EXPANDED_WIDTH}px`,
);

const sidebarToggleLabel = computed<string>(() =>
  isPinnedCollapsed.value ? t("nav.pinSidebar") : t("nav.collapseSidebar"),
);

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

const activeWorkspaceSectionLabel = computed<string | null>(() => {
  if (route.name === "workspace-files") {
    return t("nav.files");
  }
  if (route.name === "workspace-inspector") {
    return t("nav.inspector");
  }
  if (route.name === "workspace-assets") {
    return t("nav.assets");
  }
  return null;
});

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

function clearHoverTimer(): void {
  if (hoverTimer !== null) {
    clearTimeout(hoverTimer);
    hoverTimer = null;
  }
}

function resetHover(): void {
  clearHoverTimer();
  isHoverExpanded.value = false;
}

function scheduleHover(next: boolean, delayMs: number): void {
  clearHoverTimer();
  if (!isPinnedCollapsed.value || isHoverExpanded.value === next) {
    return;
  }
  hoverTimer = setTimeout(() => {
    hoverTimer = null;
    if (isPinnedCollapsed.value) {
      isHoverExpanded.value = next;
    }
  }, delayMs);
}

function toggleSidebarPin(): void {
  resetHover();
  if (isCompactViewport.value) {
    return;
  }
  if (isPinnedCollapsed.value) {
    preferences.setSidebarMode(isDenseWorkbench.value ? "expanded" : "auto");
  } else {
    preferences.setSidebarMode(isDenseWorkbench.value ? "auto" : "collapsed");
  }
}

const onCompactMediaChange = (event: MediaQueryListEvent): void => {
  isCompactViewport.value = event.matches;
};

watch(isPinnedCollapsed, (collapsed) => {
  if (!collapsed) {
    resetHover();
  }
});

watch(() => route.fullPath, resetHover);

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
  compactMedia.addEventListener("change", onCompactMediaChange);
  realtimeStore.connect();
});

onUnmounted(() => {
  clearHoverTimer();
  compactMedia.removeEventListener("change", onCompactMediaChange);
  realtimeStore.disconnect();
});
</script>

<template>
  <el-container class="h-full">
    <div class="relative shrink-0 transition-[width] duration-200" :style="{ width: asideSpacerWidth }">
      <aside
        class="flex h-full flex-col overflow-hidden border-r border-[var(--el-border-color-light)] bg-[var(--el-bg-color)] transition-[width,box-shadow] duration-150"
        :class="isOverlayExpanded ? 'absolute inset-y-0 left-0 z-30 shadow-xl' : 'relative'"
        :style="{ width: asidePanelWidth }"
        @mouseenter="scheduleHover(true, HOVER_OPEN_DELAY_MS)"
        @mouseleave="scheduleHover(false, HOVER_CLOSE_DELAY_MS)"
      >
        <router-link
          :to="{ name: 'workspaces' }"
          :aria-label="t('app.brand')"
          class="flex h-[60px] shrink-0 items-center border-b border-[var(--el-border-color-light)] no-underline"
          :class="isMenuCollapsed ? 'justify-center px-0' : 'gap-3 px-4'"
        >
          <el-icon :size="24" color="var(--el-color-primary)" class="shrink-0">
            <Box />
          </el-icon>
          <div v-if="!isMenuCollapsed" class="min-w-0">
            <div class="truncate text-base font-semibold text-[var(--el-text-color-primary)]">
              {{ t("app.brand") }}
            </div>
            <div class="truncate text-xs text-[var(--el-text-color-secondary)]">
              {{ t("app.subtitle") }}
            </div>
          </div>
        </router-link>

        <el-menu
          :default-active="activeMenu"
          :collapse="isMenuCollapsed"
          :collapse-transition="false"
          router
          class="w-full! flex-1 overflow-y-auto border-r-0!"
          @select="resetHover"
        >
          <el-menu-item index="/">
            <el-icon><FolderOpened /></el-icon>
            <template #title>
              <span>{{ t("nav.workspaces") }}</span>
            </template>
          </el-menu-item>

          <template v-if="activeWorkspaceId">
            <div v-if="isMenuCollapsed" class="mx-3 my-2 border-t border-[var(--el-border-color-lighter)]" />
            <div
              v-else
              class="truncate px-4 pt-3 pb-1 text-xs font-medium text-[var(--el-text-color-secondary)]"
              :title="activeWorkspaceName"
            >
              {{ activeWorkspaceName }}
            </div>

            <el-menu-item :index="`/workspaces/${activeWorkspaceId}`">
              <el-icon><Odometer /></el-icon>
              <template #title>
                <span>{{ t("nav.overview") }}</span>
              </template>
            </el-menu-item>
            <el-menu-item :index="`/workspaces/${activeWorkspaceId}/files`">
              <el-icon><Files /></el-icon>
              <template #title>
                <span>{{ t("nav.files") }}</span>
              </template>
            </el-menu-item>
            <el-menu-item :index="`/workspaces/${activeWorkspaceId}/inspector`">
              <el-icon><Cpu /></el-icon>
              <template #title>
                <span>{{ t("nav.inspector") }}</span>
              </template>
            </el-menu-item>
            <el-menu-item :index="`/workspaces/${activeWorkspaceId}/assets`">
              <el-icon><Collection /></el-icon>
              <template #title>
                <span>{{ t("nav.assets") }}</span>
              </template>
            </el-menu-item>
          </template>
        </el-menu>

        <div v-if="!isCompactViewport" class="shrink-0 border-t border-[var(--el-border-color-light)] p-2">
          <el-tooltip :content="sidebarToggleLabel" placement="right" :disabled="!isMenuCollapsed">
            <el-button
              text
              :aria-label="sidebarToggleLabel"
              class="w-full!"
              :class="isMenuCollapsed ? 'justify-center!' : 'justify-start! px-2!'"
              @click="toggleSidebarPin"
            >
              <el-icon :size="16">
                <Expand v-if="isPinnedCollapsed" />
                <Fold v-else />
              </el-icon>
              <span v-if="!isMenuCollapsed" class="ml-2 truncate text-xs text-[var(--el-text-color-regular)]">
                {{ sidebarToggleLabel }}
              </span>
            </el-button>
          </el-tooltip>
        </div>
      </aside>
    </div>

    <el-container direction="vertical" class="min-w-0">
      <el-header
        class="flex items-center justify-between gap-3 border-b border-[var(--el-border-color-light)] bg-[var(--el-bg-color)] px-6!"
      >
        <div class="min-w-0 flex-1 overflow-hidden">
          <el-breadcrumb separator="/" class="whitespace-nowrap">
            <el-breadcrumb-item :to="{ name: 'workspaces' }">
              {{ t("nav.workspaces") }}
            </el-breadcrumb-item>
            <el-breadcrumb-item
              v-if="activeWorkspaceId"
              :to="
                activeWorkspaceSectionLabel
                  ? { name: 'workspace-overview', params: { workspaceId: activeWorkspaceId } }
                  : undefined
              "
            >
              {{ activeWorkspaceName }}
            </el-breadcrumb-item>
            <el-breadcrumb-item v-if="activeWorkspaceSectionLabel">
              {{ activeWorkspaceSectionLabel }}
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

      <el-main
        class="bg-[var(--el-bg-color-page)]"
        :class="isDenseWorkbench ? 'flex! flex-col overflow-hidden! p-4!' : 'overflow-y-auto p-6! pb-20!'"
      >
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
