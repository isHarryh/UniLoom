<script setup lang="ts">
import { ArrowLeft, Plus, Refresh, Search, Setting } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { storeToRefs } from "pinia";
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { extractErrorMessage, type SnapshotRecord } from "@/api/client";
import AddMountDialog from "@/components/AddMountDialog.vue";
import PluginBindDialog from "@/components/PluginBindDialog.vue";
import ScanWorkspaceDialog from "@/components/ScanWorkspaceDialog.vue";
import { usePluginsStore } from "@/stores/plugins";
import { useRealtimeStore } from "@/stores/realtime";
import { useWorkspacesStore } from "@/stores/workspaces";
import { formatDateTime } from "@/utils/format";

const props = defineProps<{
  workspaceId: string;
}>();

const { t, locale } = useI18n();
const router = useRouter();
const workspacesStore = useWorkspacesStore();
const pluginsStore = usePluginsStore();
const realtimeStore = useRealtimeStore();

const { currentWorkspace, currentSnapshots, loadingDetail, detailState } = storeToRefs(workspacesStore);
const loadErrorMessage = ref<string>("");
const addMountVisible = ref(false);
const scanDialogVisible = ref(false);
const pluginDialogVisible = ref(false);
const removingMountId = ref<string | null>(null);
const activatingSnapshotId = ref<string | null>(null);
const indexingSnapshotId = ref<string | null>(null);

const workspace = computed(() => (currentWorkspace.value?.id === props.workspaceId ? currentWorkspace.value : null));
const activeWorkspaceJob = computed(() => realtimeStore.activeJobForWorkspace(props.workspaceId));
const workspaceBusy = computed(() => activeWorkspaceJob.value !== null);
const hasMounts = computed(() => (workspace.value?.mounts?.length ?? 0) > 0);
const currentPluginInfo = computed(() => pluginsStore.getPluginById(workspace.value?.plugin_id));
const isCurrentPluginMissing = computed(() => pluginsStore.isPluginMissing(workspace.value?.plugin_id));
const hasIndexedSnapshots = computed(() => currentSnapshots.value.some((item) => Boolean(item.indexed_at)));
const scanDisabledReason = computed(() => {
  if (workspaceBusy.value) {
    return t("overview.scanDisabledBusy");
  }
  if (!hasMounts.value) {
    return t("overview.scanDisabledNoMounts");
  }
  return "";
});

function isSnapshotPipelineChanged(snapshot: SnapshotRecord): boolean {
  if (!snapshot.indexed_at || !workspace.value) {
    return false;
  }
  return (snapshot.indexed_plugin_id ?? null) !== (workspace.value.plugin_id ?? null);
}

async function loadDetail(id: string, forcePlugins = false): Promise<void> {
  loadErrorMessage.value = "";
  void pluginsStore.fetchPlugins(forcePlugins).catch(() => {
    // Keep workspace overview usable even if plugin discovery fails.
  });
  try {
    await workspacesStore.fetchWorkspaceDetail(id);
  } catch (error) {
    const msg = extractErrorMessage(error, t("common.unknownError"));
    loadErrorMessage.value = msg;
    ElMessage.error(msg);
  }
}

async function handleRemoveMount(mountId: string): Promise<void> {
  removingMountId.value = mountId;
  try {
    await workspacesStore.removeMount(props.workspaceId, mountId);
    ElMessage.success(t("overview.mountRemovedToast"));
  } catch (error) {
    ElMessage.error(extractErrorMessage(error, t("common.unknownError")));
  } finally {
    removingMountId.value = null;
  }
}

async function handleActivateSnapshot(snapshotId: string): Promise<void> {
  activatingSnapshotId.value = snapshotId;
  try {
    await workspacesStore.activateSnapshot(props.workspaceId, snapshotId);
    ElMessage.success(t("overview.activatedSnapshotToast"));
  } catch (error) {
    ElMessage.error(extractErrorMessage(error, t("common.unknownError")));
  } finally {
    activatingSnapshotId.value = null;
  }
}

async function handleIndexSnapshot(snapshotId: string): Promise<void> {
  indexingSnapshotId.value = snapshotId;
  try {
    await workspacesStore.indexSnapshot(props.workspaceId, { snapshot_id: snapshotId });
    ElMessage.info(t("overview.indexStartedToast"));
  } catch (error) {
    ElMessage.error(extractErrorMessage(error, t("common.unknownError")));
  } finally {
    indexingSnapshotId.value = null;
  }
}

function browseSnapshotFiles(snapshotId: string): void {
  void router.push({
    name: "workspace-files",
    params: { workspaceId: props.workspaceId },
    query: { snapshot: snapshotId },
  });
}

function browseSnapshotAssets(snapshotId: string): void {
  void router.push({
    name: "workspace-assets",
    params: { workspaceId: props.workspaceId },
    query: { snapshot: snapshotId },
  });
}

function goBack(): void {
  void router.push({ name: "workspaces" });
}

watch(
  () => props.workspaceId,
  (id) => {
    void loadDetail(id);
  },
  { immediate: true },
);
</script>

<template>
  <div v-loading="loadingDetail" class="mx-auto flex max-w-6xl flex-col gap-6">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex items-center gap-3">
        <el-button :icon="ArrowLeft" @click="goBack">
          {{ t("overview.backToList") }}
        </el-button>
        <h1 v-if="workspace" class="m-0 text-2xl font-semibold text-[var(--el-text-color-primary)]">
          {{ workspace.name }}
        </h1>
      </div>

      <el-button v-if="workspace" :icon="Refresh" :loading="loadingDetail" @click="loadDetail(workspaceId, true)">
        {{ t("common.refresh") }}
      </el-button>
    </div>

    <el-result
      v-if="!loadingDetail && detailState === 'not_found'"
      icon="warning"
      :title="t('overview.notFoundTitle')"
      :sub-title="t('overview.notFoundDescription')"
    >
      <template #extra>
        <el-button type="primary" @click="goBack">
          {{ t("overview.backToList") }}
        </el-button>
      </template>
    </el-result>

    <el-result
      v-else-if="!loadingDetail && detailState === 'error'"
      icon="error"
      :title="t('overview.loadErrorTitle')"
      :sub-title="loadErrorMessage || t('common.unknownError')"
    >
      <template #extra>
        <div class="flex items-center justify-center gap-2">
          <el-button type="primary" :icon="Refresh" @click="loadDetail(workspaceId)">
            {{ t("common.retry") }}
          </el-button>
          <el-button @click="goBack">
            {{ t("overview.backToList") }}
          </el-button>
        </div>
      </template>
    </el-result>

    <template v-else-if="workspace">
      <el-alert
        v-if="activeWorkspaceJob"
        type="info"
        :title="t('overview.busyBanner', { title: activeWorkspaceJob.title })"
        :closable="false"
        show-icon
      />

      <el-alert
        v-if="isCurrentPluginMissing && workspace.plugin_id"
        type="warning"
        :title="t('overview.pluginMissingBannerTitle', { pluginId: workspace.plugin_id })"
        :closable="false"
        show-icon
      >
        <template #default>
          <div class="mt-1 flex flex-wrap items-center justify-between gap-2">
            <span>{{ t("overview.pluginMissingBannerDescription") }}</span>
            <el-button
              size="small"
              type="warning"
              plain
              :icon="Setting"
              :disabled="workspaceBusy"
              @click="pluginDialogVisible = true"
            >
              {{ t("overview.managePluginButton") }}
            </el-button>
          </div>
        </template>
      </el-alert>

      <el-card shadow="never">
        <template #header>
          <span class="font-medium">{{ t("overview.basicInfoTitle") }}</span>
        </template>

        <el-descriptions :column="2" border>
          <el-descriptions-item :label="t('overview.fields.name')">
            {{ workspace.name }}
          </el-descriptions-item>
          <el-descriptions-item :label="t('overview.fields.id')">
            <code>{{ workspace.id }}</code>
          </el-descriptions-item>
          <el-descriptions-item :label="t('overview.fields.workspaceDir')" :span="2">
            <code>{{ workspace.workspace_dir }}</code>
          </el-descriptions-item>
          <el-descriptions-item :label="t('overview.fields.plugin')">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex flex-wrap items-center gap-1.5">
                <template v-if="workspace.plugin_id">
                  <el-tag :type="isCurrentPluginMissing ? 'warning' : 'primary'" size="small" effect="plain">
                    {{ currentPluginInfo ? currentPluginInfo.display_name : workspace.plugin_id }}
                  </el-tag>
                  <code v-if="currentPluginInfo" class="text-xs text-[var(--el-text-color-secondary)]">
                    {{ workspace.plugin_id }}
                  </code>
                  <el-tag v-if="currentPluginInfo" type="info" size="small" effect="plain">
                    v{{ currentPluginInfo.version }}
                  </el-tag>
                  <el-tag v-else-if="isCurrentPluginMissing" type="warning" size="small" effect="light">
                    {{ t("overview.pluginMissingTag") }}
                  </el-tag>
                </template>
                <el-tag v-else type="info" size="small" effect="plain">
                  {{ t("workspaces.builtInPipeline") }}
                </el-tag>
              </div>

              <el-tooltip :disabled="!workspaceBusy" :content="t('overview.pluginManageDisabledBusy')" placement="top">
                <span>
                  <el-button
                    size="small"
                    plain
                    :icon="Setting"
                    :disabled="workspaceBusy"
                    @click="pluginDialogVisible = true"
                  >
                    {{ t("overview.managePluginButton") }}
                  </el-button>
                </span>
              </el-tooltip>
            </div>
          </el-descriptions-item>
          <el-descriptions-item :label="t('overview.fields.activeSnapshot')">
            <span>{{ workspace.active_snapshot_id ?? t("workspaces.noActiveSnapshot") }}</span>
          </el-descriptions-item>
          <el-descriptions-item :label="t('overview.fields.createdAt')" :span="2">
            {{ formatDateTime(workspace.created_at, locale) }}
          </el-descriptions-item>
        </el-descriptions>
      </el-card>

      <el-card shadow="never">
        <template #header>
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <span class="font-medium">{{ t("overview.mountsTitle") }}</span>
              <el-tag size="small" type="info" effect="plain">
                {{ workspace.mounts?.length ?? 0 }}
              </el-tag>
            </div>
            <el-button
              type="primary"
              plain
              size="small"
              :icon="Plus"
              :disabled="workspaceBusy"
              @click="addMountVisible = true"
            >
              {{ t("overview.addMountButton") }}
            </el-button>
          </div>
        </template>

        <el-table v-if="workspace.mounts && workspace.mounts.length > 0" :data="workspace.mounts">
          <el-table-column prop="id" :label="t('overview.mountColumns.id')" width="160" />
          <el-table-column prop="path" :label="t('overview.mountColumns.path')" min-width="260" show-overflow-tooltip />
          <el-table-column :label="t('overview.mountColumns.mountPoint')" width="160">
            <template #default="{ row }">
              <code>{{ row.mount_point || t("overview.rootMountPoint") }}</code>
            </template>
          </el-table-column>
          <el-table-column prop="priority" :label="t('overview.mountColumns.priority')" width="110" />
          <el-table-column :label="t('overview.mountColumns.actions')" width="100" align="right">
            <template #default="{ row }">
              <el-popconfirm
                :title="t('overview.removeMountConfirm')"
                :confirm-button-text="t('common.confirm')"
                :cancel-button-text="t('common.cancel')"
                confirm-button-type="danger"
                width="260"
                @confirm="handleRemoveMount(row.id)"
              >
                <template #reference>
                  <el-button
                    link
                    type="danger"
                    size="small"
                    :disabled="workspaceBusy"
                    :loading="removingMountId === row.id"
                  >
                    {{ t("overview.removeMountButton") }}
                  </el-button>
                </template>
              </el-popconfirm>
            </template>
          </el-table-column>
        </el-table>
        <el-empty v-else :image-size="64" :description="t('overview.mountsEmpty')" />
      </el-card>

      <el-card shadow="never">
        <template #header>
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <span class="font-medium">{{ t("overview.snapshotsTitle") }}</span>
              <el-tag size="small" type="info" effect="plain">{{ currentSnapshots.length }}</el-tag>
            </div>
            <el-tooltip :disabled="!scanDisabledReason" :content="scanDisabledReason" placement="top">
              <span>
                <el-button
                  type="primary"
                  size="small"
                  :icon="Search"
                  :disabled="!hasMounts || workspaceBusy"
                  @click="scanDialogVisible = true"
                >
                  {{ t("overview.scanButton") }}
                </el-button>
              </span>
            </el-tooltip>
          </div>
        </template>

        <el-table v-if="currentSnapshots.length > 0" :data="currentSnapshots">
          <el-table-column prop="id" :label="t('overview.snapshotColumns.id')" min-width="180" show-overflow-tooltip />
          <el-table-column
            prop="label"
            :label="t('overview.snapshotColumns.label')"
            min-width="140"
            show-overflow-tooltip
          />
          <el-table-column prop="source_type" :label="t('overview.snapshotColumns.sourceType')" width="95" />
          <el-table-column :label="t('overview.snapshotColumns.versionTag')" width="115">
            <template #default="{ row }">
              {{ row.version_tag ?? "-" }}
            </template>
          </el-table-column>
          <el-table-column :label="t('overview.snapshotColumns.status')" width="105">
            <template #default="{ row }">
              <el-tag :type="row.is_active ? 'success' : 'info'" size="small" effect="plain">
                {{ row.is_active ? t("overview.snapshotActive") : t("overview.snapshotInactive") }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column :label="t('overview.snapshotColumns.indexStatus')" min-width="210">
            <template #default="{ row }">
              <div v-if="row.indexed_at" class="flex flex-col gap-0.5">
                <div class="flex flex-wrap items-center gap-1.5">
                  <el-tag type="success" size="small" effect="light">
                    {{ t("overview.snapshotIndexed") }}
                  </el-tag>
                  <el-tooltip
                    v-if="isSnapshotPipelineChanged(row)"
                    :content="
                      t('overview.snapshotPipelineChangedTooltip', {
                        indexedPipeline: pluginsStore.resolvePipelineLabel(
                          row.indexed_plugin_id,
                          t('workspaces.builtInPipeline'),
                        ),
                        currentPipeline: pluginsStore.resolvePipelineLabel(
                          workspace.plugin_id,
                          t('workspaces.builtInPipeline'),
                        ),
                      })
                    "
                    placement="top"
                  >
                    <el-tag type="warning" size="small" effect="light">
                      {{ t("overview.snapshotPipelineChanged") }}
                    </el-tag>
                  </el-tooltip>
                </div>
                <span class="text-xs text-[var(--el-text-color-regular)]">
                  {{
                    t("overview.snapshotIndexedPipeline", {
                      pipeline: pluginsStore.resolvePipelineLabel(
                        row.indexed_plugin_id,
                        t("workspaces.builtInPipeline"),
                      ),
                    })
                  }}
                </span>
                <span class="text-xs text-[var(--el-text-color-secondary)]">
                  {{ formatDateTime(row.indexed_at, locale) }}
                </span>
              </div>
              <el-tag v-else type="info" size="small" effect="plain">
                {{ t("overview.snapshotNotIndexed") }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column :label="t('overview.snapshotColumns.createdAt')" min-width="165">
            <template #default="{ row }">
              {{ formatDateTime(row.created_at, locale) }}
            </template>
          </el-table-column>
          <el-table-column :label="t('overview.snapshotColumns.actions')" width="285" align="right">
            <template #default="{ row }">
              <div class="flex items-center justify-end gap-2">
                <el-button link type="primary" size="small" @click="browseSnapshotFiles(row.id)">
                  {{ t("overview.browseFilesButton") }}
                </el-button>
                <el-button v-if="row.indexed_at" link type="success" size="small" @click="browseSnapshotAssets(row.id)">
                  {{ t("overview.browseAssetsButton") }}
                </el-button>
                <el-button
                  v-if="!row.is_active"
                  link
                  type="primary"
                  size="small"
                  :loading="activatingSnapshotId === row.id"
                  @click="handleActivateSnapshot(row.id)"
                >
                  {{ t("overview.activateSnapshotButton") }}
                </el-button>
                <el-button
                  link
                  type="primary"
                  size="small"
                  :disabled="workspaceBusy"
                  :loading="indexingSnapshotId === row.id"
                  @click="handleIndexSnapshot(row.id)"
                >
                  {{ row.indexed_at ? t("overview.reindexSnapshotButton") : t("overview.indexSnapshotButton") }}
                </el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
        <el-empty v-else :image-size="64" :description="t('overview.snapshotsEmpty')" />
      </el-card>

      <AddMountDialog v-model="addMountVisible" :workspace-id="workspaceId" />
      <ScanWorkspaceDialog v-model="scanDialogVisible" :workspace-id="workspaceId" />
      <PluginBindDialog
        v-model="pluginDialogVisible"
        :workspace="workspace"
        :workspace-busy="workspaceBusy"
        :has-indexed-snapshots="hasIndexedSnapshots"
      />
    </template>
  </div>
</template>
