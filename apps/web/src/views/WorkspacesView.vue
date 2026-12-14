<script setup lang="ts">
import { FolderOpened, Plus, Refresh } from "@element-plus/icons-vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { storeToRefs } from "pinia";
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { extractErrorMessage, type WorkspaceSummary } from "@/api/client";
import OpenWorkspaceDialog from "@/components/OpenWorkspaceDialog.vue";
import { type RecentWorkspaceItem, usePreferencesStore } from "@/stores/preferences";
import { useRealtimeStore } from "@/stores/realtime";
import { useWorkspacesStore } from "@/stores/workspaces";

const { t } = useI18n();
const router = useRouter();

const workspacesStore = useWorkspacesStore();
const preferences = usePreferencesStore();
const realtimeStore = useRealtimeStore();

const { workspaces, loadingList } = storeToRefs(workspacesStore);
const { recentWorkspaces } = storeToRefs(preferences);

const dialogVisible = ref(false);
const reopeningDir = ref<string | null>(null);
const closingWorkspaceId = ref<string | null>(null);

async function loadList(): Promise<void> {
  try {
    await workspacesStore.fetchWorkspaces();
  } catch (error) {
    ElMessage.error(extractErrorMessage(error, t("common.unknownError")));
  }
}

function enterWorkspace(workspace: WorkspaceSummary): void {
  void router.push({
    name: "workspace-overview",
    params: { workspaceId: workspace.id },
  });
}

async function handleCloseWorkspace(workspace: WorkspaceSummary): Promise<void> {
  if (closingWorkspaceId.value !== null || realtimeStore.isWorkspaceBusy(workspace.id)) {
    return;
  }
  try {
    await ElMessageBox.confirm(
      t("workspaces.closeConfirmMessage", { name: workspace.name }),
      t("workspaces.closeConfirmTitle"),
      {
        type: "warning",
        confirmButtonText: t("common.confirm"),
        cancelButtonText: t("common.cancel"),
      },
    );
  } catch {
    return;
  }

  closingWorkspaceId.value = workspace.id;
  try {
    await workspacesStore.closeWorkspace(workspace.id);
    ElMessage.success(t("workspaces.closedToast", { name: workspace.name }));
  } catch (error) {
    ElMessage.error(extractErrorMessage(error, t("common.unknownError")));
  } finally {
    closingWorkspaceId.value = null;
  }
}

async function handleReopenRecent(item: RecentWorkspaceItem): Promise<void> {
  if (reopeningDir.value !== null) {
    return;
  }
  reopeningDir.value = item.workspace_dir;
  try {
    const opened = await workspacesStore.openWorkspace({
      workspace_dir: item.workspace_dir,
      create_if_missing: false,
      mount_self: false,
    });
    ElMessage.success(t("workspaces.openedToast", { name: opened.name }));
    enterWorkspace(opened);
  } catch (error) {
    ElMessage.error(extractErrorMessage(error, t("common.unknownError")));
  } finally {
    reopeningDir.value = null;
  }
}

onMounted(() => {
  void loadList();
});
</script>

<template>
  <div class="mx-auto flex max-w-6xl flex-col gap-6">
    <div class="flex flex-wrap items-start justify-between gap-4">
      <div>
        <h1 class="m-0 text-2xl font-semibold text-[var(--el-text-color-primary)]">
          {{ t("workspaces.title") }}
        </h1>
        <p class="mt-1 mb-0 text-sm text-[var(--el-text-color-secondary)]">
          {{ t("workspaces.description") }}
        </p>
      </div>
      <div class="flex items-center gap-2">
        <el-button :icon="Refresh" :loading="loadingList" @click="loadList">
          {{ t("common.refresh") }}
        </el-button>
        <el-button type="primary" :icon="Plus" @click="dialogVisible = true">
          {{ t("workspaces.openButton") }}
        </el-button>
      </div>
    </div>

    <el-card shadow="never">
      <template #header>
        <div class="flex items-center justify-between">
          <span class="font-medium">{{ t("workspaces.openSectionTitle") }}</span>
          <el-tag size="small" type="info" effect="plain">{{ workspaces.length }}</el-tag>
        </div>
      </template>

      <el-table v-if="workspaces.length > 0" v-loading="loadingList" :data="workspaces" stripe>
        <el-table-column prop="name" :label="t('workspaces.columns.name')" min-width="160">
          <template #default="{ row }">
            <el-button link type="primary" @click="enterWorkspace(row)">
              <el-icon class="mr-1"><FolderOpened /></el-icon>
              {{ row.name }}
            </el-button>
          </template>
        </el-table-column>

        <el-table-column
          prop="workspace_dir"
          :label="t('workspaces.columns.path')"
          min-width="240"
          show-overflow-tooltip
        />

        <el-table-column :label="t('workspaces.columns.plugin')" min-width="170">
          <template #default="{ row }">
            <el-tag :type="row.plugin_id ? 'primary' : 'info'" size="small" effect="plain">
              {{ row.plugin_id ?? t("workspaces.builtInPipeline") }}
            </el-tag>
          </template>
        </el-table-column>

        <el-table-column :label="t('workspaces.columns.mounts')" width="110">
          <template #default="{ row }">
            {{ t("workspaces.mountCountUnit", { count: row.mounts?.length ?? 0 }) }}
          </template>
        </el-table-column>

        <el-table-column :label="t('workspaces.columns.snapshot')" min-width="150">
          <template #default="{ row }">
            <span class="text-xs text-[var(--el-text-color-secondary)]">
              {{ row.active_snapshot_id ?? t("workspaces.noActiveSnapshot") }}
            </span>
          </template>
        </el-table-column>

        <el-table-column :label="t('workspaces.columns.actions')" width="160" fixed="right">
          <template #default="{ row }">
            <div class="flex items-center gap-2">
              <el-button size="small" type="primary" plain @click="enterWorkspace(row)">
                {{ t("workspaces.enterButton") }}
              </el-button>
              <el-tooltip
                :disabled="!realtimeStore.isWorkspaceBusy(row.id)"
                :content="t('workspaces.closeDisabledBusy')"
                placement="top"
              >
                <span>
                  <el-button
                    size="small"
                    type="danger"
                    link
                    :loading="closingWorkspaceId === row.id"
                    :disabled="
                      realtimeStore.isWorkspaceBusy(row.id) ||
                      (closingWorkspaceId !== null && closingWorkspaceId !== row.id)
                    "
                    @click="handleCloseWorkspace(row)"
                  >
                    {{ t("workspaces.closeButton") }}
                  </el-button>
                </span>
              </el-tooltip>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <el-empty v-else v-loading="loadingList" :description="t('workspaces.emptyOpen')">
        <el-button type="primary" :icon="Plus" @click="dialogVisible = true">
          {{ t("workspaces.openButton") }}
        </el-button>
      </el-empty>
    </el-card>

    <el-card shadow="never">
      <template #header>
        <div class="flex items-center justify-between">
          <span class="font-medium">{{ t("workspaces.recentSectionTitle") }}</span>
          <el-button
            v-if="recentWorkspaces.length > 0"
            size="small"
            link
            type="info"
            @click="preferences.clearRecentWorkspaces()"
          >
            {{ t("workspaces.clearRecent") }}
          </el-button>
        </div>
      </template>

      <el-table v-if="recentWorkspaces.length > 0" :data="recentWorkspaces" size="small">
        <el-table-column prop="name" :label="t('workspaces.columns.name')" min-width="160" />
        <el-table-column
          prop="workspace_dir"
          :label="t('workspaces.columns.path')"
          min-width="280"
          show-overflow-tooltip
        />
        <el-table-column :label="t('workspaces.columns.actions')" width="180" fixed="right">
          <template #default="{ row }">
            <div class="flex items-center gap-2">
              <el-button
                size="small"
                type="primary"
                plain
                :loading="reopeningDir === row.workspace_dir"
                :disabled="reopeningDir !== null && reopeningDir !== row.workspace_dir"
                @click="handleReopenRecent(row)"
              >
                {{ t("workspaces.reopenButton") }}
              </el-button>
              <el-button size="small" link type="info" @click="preferences.removeRecentWorkspace(row.workspace_dir)">
                {{ t("workspaces.removeRecent") }}
              </el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <el-empty v-else :image-size="64" :description="t('workspaces.emptyRecent')" />
    </el-card>

    <OpenWorkspaceDialog v-model="dialogVisible" @opened="enterWorkspace" />
  </div>
</template>
