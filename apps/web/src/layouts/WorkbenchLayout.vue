<script setup lang="ts">
import { Box, Connection, FolderOpened, Monitor, Moon, Odometer, Sunny } from "@element-plus/icons-vue";
import { storeToRefs } from "pinia";
import { computed, onMounted, onUnmounted } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { useHealthStore } from "@/stores/health";
import { type ThemeMode, usePreferencesStore } from "@/stores/preferences";
import { useWorkspacesStore } from "@/stores/workspaces";

const { t } = useI18n();
const route = useRoute();

const preferences = usePreferencesStore();
const healthStore = useHealthStore();
const workspacesStore = useWorkspacesStore();

const { locale, themeMode } = storeToRefs(preferences);
const { status: healthStatus, checking: healthChecking } = storeToRefs(healthStore);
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

const healthTagType = computed<"success" | "danger" | "info">(() => {
  if (healthStatus.value === "online") {
    return "success";
  }
  if (healthStatus.value === "offline") {
    return "danger";
  }
  return "info";
});

const healthLabel = computed<string>(() => {
  if (healthStatus.value === "online") {
    return t("header.backendOnline");
  }
  if (healthStatus.value === "offline") {
    return t("header.backendOffline");
  }
  return t("header.backendChecking");
});

const themeOptions = computed<Array<{ value: ThemeMode; label: string }>>(() => [
  { value: "system", label: t("header.theme.system") },
  { value: "light", label: t("header.theme.light") },
  { value: "dark", label: t("header.theme.dark") },
]);

onMounted(() => {
  healthStore.startPolling();
});

onUnmounted(() => {
  healthStore.stopPolling();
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

        <el-menu-item-group v-if="activeWorkspaceId" :title="activeWorkspaceName || t('nav.currentWorkspace')">
          <el-menu-item :index="`/workspaces/${activeWorkspaceId}`">
            <el-icon><Odometer /></el-icon>
            <span>{{ t("nav.overview") }}</span>
          </el-menu-item>
        </el-menu-item-group>
      </el-menu>
    </el-aside>

    <el-container direction="vertical" class="min-w-0">
      <el-header
        class="flex items-center justify-between border-b border-[var(--el-border-color-light)] bg-[var(--el-bg-color)] px-6!"
      >
        <div class="flex min-w-0 items-center gap-2">
          <el-breadcrumb separator="/">
            <el-breadcrumb-item :to="{ name: 'workspaces' }">
              {{ t("nav.workspaces") }}
            </el-breadcrumb-item>
            <el-breadcrumb-item v-if="activeWorkspaceId">
              {{ activeWorkspaceName }}
            </el-breadcrumb-item>
          </el-breadcrumb>
        </div>

        <div class="flex items-center gap-3">
          <el-tooltip :content="t('header.refreshHealth')" placement="bottom">
            <el-button text size="small" :loading="healthChecking" @click="healthStore.checkHealth()">
              <el-tag :type="healthTagType" effect="light" round>
                <span class="inline-flex items-center gap-1">
                  <el-icon><Connection /></el-icon>
                  {{ healthLabel }}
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
              {{ locale === "zh-CN" ? "中文" : "English" }}
            </el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="zh-CN" :disabled="locale === 'zh-CN'"> 中文 (简体) </el-dropdown-item>
                <el-dropdown-item command="en-US" :disabled="locale === 'en-US'"> English </el-dropdown-item>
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

      <el-main class="overflow-y-auto bg-[var(--el-bg-color-page)] p-6!">
        <router-view />
      </el-main>
    </el-container>
  </el-container>
</template>
