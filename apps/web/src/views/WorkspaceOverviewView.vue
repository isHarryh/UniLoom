<script setup lang="ts">
import { ArrowLeft, Refresh } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { storeToRefs } from "pinia";
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { extractErrorMessage } from "@/api/client";
import { useWorkspacesStore } from "@/stores/workspaces";

const props = defineProps<{
  workspaceId: string;
}>();

const { t, locale } = useI18n();
const router = useRouter();
const workspacesStore = useWorkspacesStore();

const { currentWorkspace, currentSnapshots, loadingDetail, detailState } = storeToRefs(workspacesStore);
const loadErrorMessage = ref<string>("");

const workspace = computed(() => (currentWorkspace.value?.id === props.workspaceId ? currentWorkspace.value : null));

function formatDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat(locale.value, {
    dateStyle: "medium",
    timeStyle: "medium",
  }).format(date);
}

async function loadDetail(id: string): Promise<void> {
  loadErrorMessage.value = "";
  try {
    await workspacesStore.fetchWorkspaceDetail(id);
  } catch (error) {
    const msg = extractErrorMessage(error, t("common.unknownError"));
    loadErrorMessage.value = msg;
    ElMessage.error(msg);
  }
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

      <el-button v-if="workspace" :icon="Refresh" :loading="loadingDetail" @click="loadDetail(workspaceId)">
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
            <el-tag :type="workspace.plugin_id ? 'primary' : 'info'" size="small" effect="plain">
              {{ workspace.plugin_id ?? t("workspaces.builtInPipeline") }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item :label="t('overview.fields.activeSnapshot')">
            <span>{{ workspace.active_snapshot_id ?? t("workspaces.noActiveSnapshot") }}</span>
          </el-descriptions-item>
          <el-descriptions-item :label="t('overview.fields.createdAt')" :span="2">
            {{ formatDateTime(workspace.created_at) }}
          </el-descriptions-item>
        </el-descriptions>
      </el-card>

      <el-card shadow="never">
        <template #header>
          <div class="flex items-center justify-between">
            <span class="font-medium">{{ t("overview.mountsTitle") }}</span>
            <el-tag size="small" type="info" effect="plain">
              {{ workspace.mounts?.length ?? 0 }}
            </el-tag>
          </div>
        </template>

        <el-table v-if="workspace.mounts && workspace.mounts.length > 0" :data="workspace.mounts">
          <el-table-column prop="id" :label="t('overview.mountColumns.id')" width="180" />
          <el-table-column prop="path" :label="t('overview.mountColumns.path')" min-width="260" show-overflow-tooltip />
          <el-table-column :label="t('overview.mountColumns.mountPoint')" width="180">
            <template #default="{ row }">
              <code>{{ row.mount_point || t("overview.rootMountPoint") }}</code>
            </template>
          </el-table-column>
          <el-table-column prop="priority" :label="t('overview.mountColumns.priority')" width="130" />
        </el-table>
        <el-empty v-else :image-size="64" :description="t('overview.mountsEmpty')" />
      </el-card>

      <el-card shadow="never">
        <template #header>
          <div class="flex items-center justify-between">
            <span class="font-medium">{{ t("overview.snapshotsTitle") }}</span>
            <el-tag size="small" type="info" effect="plain">{{ currentSnapshots.length }}</el-tag>
          </div>
        </template>

        <el-table v-if="currentSnapshots.length > 0" :data="currentSnapshots">
          <el-table-column prop="id" :label="t('overview.snapshotColumns.id')" min-width="200" />
          <el-table-column prop="label" :label="t('overview.snapshotColumns.label')" min-width="180" />
          <el-table-column prop="source_type" :label="t('overview.snapshotColumns.sourceType')" width="110" />
          <el-table-column :label="t('overview.snapshotColumns.versionTag')" width="130">
            <template #default="{ row }">
              {{ row.version_tag ?? "-" }}
            </template>
          </el-table-column>
          <el-table-column :label="t('overview.snapshotColumns.status')" width="110">
            <template #default="{ row }">
              <el-tag :type="row.is_active ? 'success' : 'info'" size="small" effect="plain">
                {{ row.is_active ? t("overview.snapshotActive") : t("overview.snapshotInactive") }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column :label="t('overview.snapshotColumns.createdAt')" min-width="180">
            <template #default="{ row }">
              {{ formatDateTime(row.created_at) }}
            </template>
          </el-table-column>
        </el-table>
        <el-empty v-else :image-size="64" :description="t('overview.snapshotsEmpty')" />
      </el-card>
    </template>
  </div>
</template>
