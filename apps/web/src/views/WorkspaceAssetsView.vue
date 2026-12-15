<script setup lang="ts">
import { Download, Refresh, Search } from "@element-plus/icons-vue";
import { ElMessage, type TableInstance } from "element-plus";
import { storeToRefs } from "pinia";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import {
  extractErrorMessage,
  type LogicalAssetDetail,
  type LogicalAssetRecord,
  type LogicalAssetType,
  type SnapshotRecord,
} from "@/api/client";
import AssetPreviewPanel from "@/components/AssetPreviewPanel.vue";
import ExportAssetsDialog from "@/components/ExportAssetsDialog.vue";
import { useAssetsStore } from "@/stores/assets";
import { MIN_ASSET_PREVIEW_WIDTH, usePreferencesStore } from "@/stores/preferences";
import { useRealtimeStore } from "@/stores/realtime";
import { useWorkspacesStore } from "@/stores/workspaces";

const ASSET_TYPES: LogicalAssetType[] = ["image", "audio", "text", "mesh", "material", "prefab", "binary", "other"];
const SEARCH_DEBOUNCE_MS = 300;
const NARROW_VIEWPORT_QUERY = "(max-width: 1023px)";

const props = defineProps<{
  workspaceId: string;
}>();

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const workspacesStore = useWorkspacesStore();
const assetsStore = useAssetsStore();
const realtimeStore = useRealtimeStore();
const preferences = usePreferencesStore();

const {
  currentWorkspace,
  currentSnapshots,
  loadingDetail: loadingWorkspace,
  detailState,
} = storeToRefs(workspacesStore);
const {
  items: assetItems,
  total: assetTotal,
  loadingList,
  selectedDetail,
  loadingDetail: loadingAssetDetail,
} = storeToRefs(assetsStore);

const narrowMedia = window.matchMedia(NARROW_VIEWPORT_QUERY);
const isNarrowViewport = ref<boolean>(narrowMedia.matches);
const listPanelSize = ref<number | string | undefined>(undefined);
const previewPanelSize = ref<number | string>(preferences.assetPreviewWidth);
const drawerVisible = ref<boolean>(false);

const tableRef = ref<TableInstance | null>(null);
const workspaceErrorMessage = ref("");
const listErrorMessage = ref("");
const detailErrorMessage = ref("");

const selectedSnapshotId = ref<string | null>(null);
const searchInput = ref("");
const appliedQuery = ref("");
const selectedType = ref<LogicalAssetType | "">("");
const currentPage = ref(1);
const pageSize = ref(50);

const selectedRowIds = ref<number[]>([]);
const activeAssetId = ref<number | null>(null);
const indexingSnapshot = ref(false);

const exportDialogVisible = ref(false);
const singleExportAsset = ref<{ id: number; name: string } | null>(null);

let searchTimer: ReturnType<typeof setTimeout> | null = null;

const workspace = computed(() => (currentWorkspace.value?.id === props.workspaceId ? currentWorkspace.value : null));
const activeWorkspaceJob = computed(() => realtimeStore.activeJobForWorkspace(props.workspaceId));
const workspaceBusy = computed(() => activeWorkspaceJob.value !== null);

const selectedSnapshot = computed<SnapshotRecord | null>(() => {
  if (!selectedSnapshotId.value) {
    return null;
  }
  return currentSnapshots.value.find((item) => item.id === selectedSnapshotId.value) ?? null;
});

const isSnapshotIndexed = computed(() => Boolean(selectedSnapshot.value?.indexed_at));

const exportDisabledReason = computed(() => {
  if (workspaceBusy.value) {
    return t("assets.exportDisabledBusy");
  }
  if (!selectedSnapshot.value || !isSnapshotIndexed.value) {
    return t("assets.exportDisabledNotIndexed");
  }
  if (selectedRowIds.value.length === 0 && assetTotal.value === 0) {
    return t("assets.exportDisabledEmpty");
  }
  return "";
});

function formatSnapshotOptionLabel(snapshot: SnapshotRecord): string {
  const base = snapshot.label ? `${snapshot.label} (${snapshot.id})` : snapshot.id;
  const flags: string[] = [];
  if (snapshot.is_active) {
    flags.push(t("overview.snapshotActive"));
  }
  flags.push(snapshot.indexed_at ? t("overview.snapshotIndexed") : t("overview.snapshotNotIndexed"));
  return `${base} · ${flags.join(" / ")}`;
}

function assetTypeTagType(assetType: LogicalAssetType): "success" | "warning" | "primary" | "info" {
  if (assetType === "image") {
    return "success";
  }
  if (assetType === "audio") {
    return "warning";
  }
  if (assetType === "text") {
    return "primary";
  }
  return "info";
}

function resolveDefaultSnapshotId(snapshots: SnapshotRecord[]): string | null {
  if (snapshots.length === 0) {
    return null;
  }
  const querySnapshot = typeof route.query.snapshot === "string" ? route.query.snapshot : null;
  if (querySnapshot && snapshots.some((item) => item.id === querySnapshot)) {
    return querySnapshot;
  }
  if (selectedSnapshotId.value && snapshots.some((item) => item.id === selectedSnapshotId.value)) {
    return selectedSnapshotId.value;
  }
  const activeId = workspace.value?.active_snapshot_id;
  if (activeId && snapshots.some((item) => item.id === activeId)) {
    return activeId;
  }
  return snapshots[0]?.id ?? null;
}

function readRouteQuerySearch(): string {
  return typeof route.query.q === "string" ? route.query.q.trim() : "";
}

function clearRouteQuerySearch(): void {
  if (route.query.q === undefined) {
    return;
  }
  const nextQuery = { ...route.query };
  delete nextQuery.q;
  void router.replace({
    name: "workspace-assets",
    params: { workspaceId: props.workspaceId },
    query: nextQuery,
  });
}

function clearSearchTimer(): void {
  if (searchTimer !== null) {
    clearTimeout(searchTimer);
    searchTimer = null;
  }
}

function clearSelection(): void {
  selectedRowIds.value = [];
  tableRef.value?.clearSelection();
}

function reloadFromFirstPage(): void {
  currentPage.value = 1;
  clearSelection();
  void loadAssets();
}

function handleSplitterResizeEnd(_index: number, sizes: number[]): void {
  const rightWidth = sizes[1];
  if (typeof rightWidth === "number" && rightWidth >= MIN_ASSET_PREVIEW_WIDTH) {
    preferences.setAssetPreviewWidth(rightWidth);
  }
}

function ensurePreviewVisible(): void {
  if (isNarrowViewport.value) {
    drawerVisible.value = true;
    return;
  }
  if (typeof previewPanelSize.value === "number" && previewPanelSize.value < MIN_ASSET_PREVIEW_WIDTH) {
    listPanelSize.value = undefined;
    previewPanelSize.value = preferences.assetPreviewWidth;
  }
}

async function loadWorkspace(id: string): Promise<void> {
  workspaceErrorMessage.value = "";
  try {
    await workspacesStore.fetchWorkspaceDetail(id);
  } catch (error) {
    const msg = extractErrorMessage(error, t("common.unknownError"));
    workspaceErrorMessage.value = msg;
    ElMessage.error(msg);
  }
}

async function loadAssets(): Promise<void> {
  const snapshot = selectedSnapshot.value;
  if (!workspace.value || !snapshot?.indexed_at) {
    assetsStore.resetAll();
    return;
  }

  listErrorMessage.value = "";
  try {
    const page = await assetsStore.fetchLogicalAssets(props.workspaceId, {
      snapshot_id: snapshot.id,
      asset_type: selectedType.value || null,
      query: appliedQuery.value,
      offset: (currentPage.value - 1) * pageSize.value,
      limit: pageSize.value,
    });
    if (!page) {
      return;
    }
    if (activeAssetId.value !== null && !page.items.some((item) => item.id === activeAssetId.value)) {
      activeAssetId.value = null;
      detailErrorMessage.value = "";
      drawerVisible.value = false;
      assetsStore.clearSelectedDetail();
    }
  } catch (error) {
    const msg = extractErrorMessage(error, t("common.unknownError"));
    listErrorMessage.value = msg;
    ElMessage.error(msg);
  }
}

async function loadAssetDetail(assetId: number): Promise<void> {
  activeAssetId.value = assetId;
  detailErrorMessage.value = "";
  try {
    await assetsStore.fetchLogicalAssetDetail(props.workspaceId, assetId);
  } catch (error) {
    if (activeAssetId.value === assetId) {
      detailErrorMessage.value = extractErrorMessage(error, t("common.unknownError"));
    }
  }
}

function handleSelectionChange(rows: LogicalAssetRecord[]): void {
  selectedRowIds.value = rows.map((row) => row.id);
}

function handleRowClick(row: LogicalAssetRecord): void {
  ensurePreviewVisible();
  if (activeAssetId.value === row.id && selectedDetail.value?.id === row.id && !detailErrorMessage.value) {
    return;
  }
  void loadAssetDetail(row.id);
}

function handleSnapshotChange(snapshotId: string): void {
  if (snapshotId === selectedSnapshotId.value) {
    return;
  }
  void router.replace({
    name: "workspace-assets",
    params: { workspaceId: props.workspaceId },
    query: { snapshot: snapshotId },
  });
}

function applySearchImmediately(): void {
  clearSearchTimer();
  const next = searchInput.value.trim();
  if (appliedQuery.value !== next) {
    appliedQuery.value = next;
    clearRouteQuerySearch();
    reloadFromFirstPage();
  }
}

function handlePageChange(): void {
  clearSelection();
  void loadAssets();
}

function openBatchExportDialog(): void {
  singleExportAsset.value = null;
  exportDialogVisible.value = true;
}

function openSingleExportDialog(asset: LogicalAssetDetail): void {
  singleExportAsset.value = { id: asset.id, name: asset.name };
  exportDialogVisible.value = true;
}

async function handleIndexSelectedSnapshot(): Promise<void> {
  if (!selectedSnapshot.value) {
    return;
  }
  indexingSnapshot.value = true;
  try {
    await workspacesStore.indexSnapshot(props.workspaceId, { snapshot_id: selectedSnapshot.value.id });
    ElMessage.info(t("overview.indexStartedToast"));
  } catch (error) {
    ElMessage.error(extractErrorMessage(error, t("common.unknownError")));
  } finally {
    indexingSnapshot.value = false;
  }
}

function goToOverview(): void {
  void router.push({ name: "workspace-overview", params: { workspaceId: props.workspaceId } });
}

function handleInspectMemberObject(objectId: number): void {
  const query: Record<string, string> = {
    tab: "objects",
    object: String(objectId),
  };
  if (selectedSnapshotId.value) {
    query.snapshot = selectedSnapshotId.value;
  }
  void router.push({
    name: "workspace-inspector",
    params: { workspaceId: props.workspaceId },
    query,
  });
}

const onNarrowMediaChange = (event: MediaQueryListEvent): void => {
  isNarrowViewport.value = event.matches;
  listPanelSize.value = undefined;
  if (!event.matches) {
    drawerVisible.value = false;
  }
};

watch(exportDialogVisible, (visible) => {
  if (!visible) {
    singleExportAsset.value = null;
  }
});

watch(searchInput, (value) => {
  clearSearchTimer();
  const trimmed = value.trim();
  if (trimmed === appliedQuery.value) {
    return;
  }
  searchTimer = setTimeout(() => {
    searchTimer = null;
    appliedQuery.value = trimmed;
    clearRouteQuerySearch();
    reloadFromFirstPage();
  }, SEARCH_DEBOUNCE_MS);
});

watch(
  () => route.query.q,
  (raw) => {
    if (typeof raw !== "string") {
      return;
    }
    const next = raw.trim();
    if (next === appliedQuery.value) {
      return;
    }
    clearSearchTimer();
    searchInput.value = next;
    appliedQuery.value = next;
    reloadFromFirstPage();
  },
);

watch(
  () => props.workspaceId,
  (id) => {
    clearSearchTimer();
    const initialQuery = readRouteQuerySearch();
    selectedSnapshotId.value = null;
    searchInput.value = initialQuery;
    appliedQuery.value = initialQuery;
    selectedType.value = "";
    currentPage.value = 1;
    clearSelection();
    activeAssetId.value = null;
    drawerVisible.value = false;
    listErrorMessage.value = "";
    detailErrorMessage.value = "";
    assetsStore.resetAll();
    void loadWorkspace(id);
  },
  { immediate: true },
);

watch(
  [() => workspace.value?.id ?? null, () => currentSnapshots.value, () => route.query.snapshot],
  ([wsId, snapshots]) => {
    if (!wsId) {
      return;
    }
    const nextSnapshotId = resolveDefaultSnapshotId(snapshots);
    if (nextSnapshotId !== selectedSnapshotId.value) {
      clearSearchTimer();
      selectedSnapshotId.value = nextSnapshotId;
      currentPage.value = 1;
      clearSelection();
      activeAssetId.value = null;
      drawerVisible.value = false;
      detailErrorMessage.value = "";
      assetsStore.clearSelectedDetail();
    }
  },
  { immediate: true },
);

watch(
  [() => selectedSnapshot.value?.id ?? null, () => selectedSnapshot.value?.indexed_at ?? null],
  ([snapshotId, indexedAt]) => {
    if (snapshotId && indexedAt) {
      void loadAssets();
    } else {
      assetsStore.resetAll();
      activeAssetId.value = null;
      drawerVisible.value = false;
      clearSelection();
    }
  },
  { immediate: true },
);

onMounted(() => {
  narrowMedia.addEventListener("change", onNarrowMediaChange);
});

onUnmounted(() => {
  clearSearchTimer();
  narrowMedia.removeEventListener("change", onNarrowMediaChange);
  assetsStore.resetAll();
});
</script>

<template>
  <div v-loading="loadingWorkspace" class="flex h-full min-h-0 flex-col gap-3">
    <div class="flex shrink-0 flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-center gap-3">
        <h1 class="m-0 text-xl font-semibold text-[var(--el-text-color-primary)]">
          {{ t("assets.title") }}
        </h1>
        <el-select
          v-if="workspace && currentSnapshots.length > 0"
          :model-value="selectedSnapshotId ?? undefined"
          class="w-[280px]! sm:w-[320px]!"
          size="default"
          :placeholder="t('assets.snapshotPlaceholder')"
          @change="handleSnapshotChange"
        >
          <el-option
            v-for="snap in currentSnapshots"
            :key="snap.id"
            :label="formatSnapshotOptionLabel(snap)"
            :value="snap.id"
          />
        </el-select>
      </div>

      <div v-if="workspace" class="flex items-center gap-2">
        <el-button :icon="Refresh" :loading="loadingList" :disabled="!isSnapshotIndexed" @click="loadAssets">
          {{ t("common.refresh") }}
        </el-button>
        <el-tooltip :disabled="!exportDisabledReason" :content="exportDisabledReason" placement="bottom">
          <span>
            <el-button
              type="primary"
              :icon="Download"
              :disabled="Boolean(exportDisabledReason)"
              @click="openBatchExportDialog"
            >
              {{
                selectedRowIds.length > 0
                  ? t("assets.exportSelectedButton", { count: selectedRowIds.length })
                  : t("assets.exportButton")
              }}
            </el-button>
          </span>
        </el-tooltip>
      </div>
    </div>

    <el-result
      v-if="!loadingWorkspace && detailState === 'not_found'"
      icon="warning"
      :title="t('overview.notFoundTitle')"
      :sub-title="t('overview.notFoundDescription')"
    >
      <template #extra>
        <el-button type="primary" @click="void router.push({ name: 'workspaces' })">
          {{ t("overview.backToList") }}
        </el-button>
      </template>
    </el-result>

    <el-result
      v-else-if="!loadingWorkspace && detailState === 'error'"
      icon="error"
      :title="t('overview.loadErrorTitle')"
      :sub-title="workspaceErrorMessage || t('common.unknownError')"
    >
      <template #extra>
        <el-button type="primary" :icon="Refresh" @click="loadWorkspace(workspaceId)">
          {{ t("common.retry") }}
        </el-button>
      </template>
    </el-result>

    <template v-else-if="workspace">
      <el-alert
        v-if="activeWorkspaceJob"
        class="shrink-0"
        type="info"
        :title="t('assets.busyBanner', { title: activeWorkspaceJob.title })"
        :closable="false"
        show-icon
      />

      <el-card v-if="currentSnapshots.length === 0" shadow="never">
        <el-empty :image-size="72" :description="t('assets.noSnapshotsDescription')">
          <el-button type="primary" @click="goToOverview">
            {{ t("assets.goToOverviewButton") }}
          </el-button>
        </el-empty>
      </el-card>

      <el-card v-else-if="selectedSnapshot && !isSnapshotIndexed" shadow="never">
        <el-empty :image-size="72" :description="t('assets.notIndexedDescription')">
          <div class="flex items-center justify-center gap-2">
            <el-button
              type="primary"
              :disabled="workspaceBusy"
              :loading="indexingSnapshot"
              @click="handleIndexSelectedSnapshot"
            >
              {{ t("assets.indexNowButton") }}
            </el-button>
            <el-button @click="goToOverview">
              {{ t("assets.goToOverviewButton") }}
            </el-button>
          </div>
        </el-empty>
      </el-card>

      <template v-else-if="selectedSnapshot">
        <div
          class="flex shrink-0 flex-wrap items-center justify-between gap-3 rounded-md border border-[var(--el-border-color-light)] bg-[var(--el-bg-color)] px-3.5 py-2.5"
        >
          <div class="flex flex-wrap items-center gap-2.5">
            <el-input
              v-model="searchInput"
              class="w-[240px]! sm:w-[280px]!"
              :prefix-icon="Search"
              :placeholder="t('assets.filters.searchPlaceholder')"
              clearable
              @keyup.enter="applySearchImmediately"
              @clear="applySearchImmediately"
            />

            <el-select
              v-model="selectedType"
              class="w-[140px]!"
              :placeholder="t('assets.filters.allTypes')"
              clearable
              value-on-clear=""
              @change="reloadFromFirstPage"
            >
              <el-option :label="t('assets.filters.allTypes')" value="" />
              <el-option
                v-for="assetType in ASSET_TYPES"
                :key="assetType"
                :label="t(`assets.types.${assetType}`)"
                :value="assetType"
              />
            </el-select>
          </div>

          <div class="flex items-center gap-2.5 text-sm text-[var(--el-text-color-secondary)]">
            <span>{{ t("assets.totalCount", { count: assetTotal }) }}</span>
            <template v-if="selectedRowIds.length > 0">
              <el-tag size="small" type="primary" effect="light">
                {{ t("assets.selectedCount", { count: selectedRowIds.length }) }}
              </el-tag>
              <el-button link size="small" @click="clearSelection">
                {{ t("assets.clearSelection") }}
              </el-button>
            </template>
          </div>
        </div>

        <el-alert
          v-if="listErrorMessage"
          class="shrink-0"
          type="error"
          :title="listErrorMessage"
          :closable="false"
          show-icon
        />

        <div class="min-h-0 flex-1">
          <el-splitter
            class="h-full overflow-hidden rounded-md border border-[var(--el-border-color-light)] bg-[var(--el-bg-color)]"
            lazy
            @resize-end="handleSplitterResizeEnd"
          >
            <el-splitter-panel v-model:size="listPanelSize" :min="isNarrowViewport ? 0 : 360">
              <div class="flex h-full min-h-0 flex-col overflow-hidden">
                <div class="min-h-0 flex-1">
                  <el-table
                    ref="tableRef"
                    v-loading="loadingList"
                    :data="assetItems"
                    row-key="id"
                    height="100%"
                    highlight-current-row
                    :current-row-key="activeAssetId ?? undefined"
                    class="cursor-pointer"
                    @selection-change="handleSelectionChange"
                    @row-click="handleRowClick"
                  >
                    <el-table-column type="selection" width="44" />
                    <el-table-column :label="t('assets.columns.name')" :min-width="isNarrowViewport ? 200 : 220">
                      <template #default="{ row }">
                        <div class="flex min-w-0 flex-col gap-0.5">
                          <span class="truncate font-medium" :title="row.name">{{ row.name }}</span>
                          <span
                            v-if="row.display_path && row.display_path !== row.name"
                            class="truncate font-mono text-xs text-[var(--el-text-color-secondary)]"
                            :title="row.display_path"
                          >
                            {{ row.display_path }}
                          </span>
                        </div>
                      </template>
                    </el-table-column>
                    <el-table-column :label="t('assets.columns.type')" :width="isNarrowViewport ? 92 : 96">
                      <template #default="{ row }">
                        <el-tag :type="assetTypeTagType(row.asset_type)" size="small" effect="light">
                          {{ t(`assets.types.${row.asset_type}`) }}
                        </el-tag>
                      </template>
                    </el-table-column>
                    <el-table-column
                      v-if="!isNarrowViewport"
                      prop="source_vpath"
                      :label="t('assets.columns.sourceVpath')"
                      min-width="160"
                      show-overflow-tooltip
                    />

                    <template #empty>
                      <el-empty :image-size="64" :description="t('assets.emptyList')" />
                    </template>
                  </el-table>
                </div>

                <div
                  class="flex shrink-0 items-center justify-start border-t border-[var(--el-border-color-light)] px-3 py-2"
                >
                  <el-pagination
                    v-model:current-page="currentPage"
                    v-model:page-size="pageSize"
                    :total="assetTotal"
                    :page-sizes="[20, 50, 100]"
                    :layout="isNarrowViewport ? 'total, prev, pager, next' : 'total, sizes, prev, pager, next'"
                    size="small"
                    background
                    @current-change="handlePageChange"
                    @size-change="reloadFromFirstPage"
                  />
                </div>
              </div>
            </el-splitter-panel>

            <el-splitter-panel
              v-if="!isNarrowViewport"
              v-model:size="previewPanelSize"
              :min="MIN_ASSET_PREVIEW_WIDTH"
              max="60%"
              collapsible
            >
              <AssetPreviewPanel
                :workspace-id="workspaceId"
                :asset="selectedDetail"
                :loading="loadingAssetDetail"
                :error-message="detailErrorMessage"
                :export-disabled="workspaceBusy"
                @retry="activeAssetId !== null && loadAssetDetail(activeAssetId)"
                @export-single="openSingleExportDialog"
                @inspect-object="handleInspectMemberObject"
              />
            </el-splitter-panel>
          </el-splitter>

          <el-drawer
            v-if="isNarrowViewport"
            v-model="drawerVisible"
            direction="rtl"
            size="min(460px, 92vw)"
            :resizable="{ minSize: MIN_ASSET_PREVIEW_WIDTH, maxSize: '92%' }"
            :with-header="false"
            body-class="p-0! h-full overflow-hidden"
          >
            <AssetPreviewPanel
              :workspace-id="workspaceId"
              :asset="selectedDetail"
              :loading="loadingAssetDetail"
              :error-message="detailErrorMessage"
              :export-disabled="workspaceBusy"
              closable
              @close="drawerVisible = false"
              @retry="activeAssetId !== null && loadAssetDetail(activeAssetId)"
              @export-single="openSingleExportDialog"
              @inspect-object="handleInspectMemberObject"
            />
          </el-drawer>
        </div>

        <ExportAssetsDialog
          v-model="exportDialogVisible"
          :workspace-id="workspaceId"
          :snapshot-id="selectedSnapshot.id"
          :selected-ids="selectedRowIds"
          :active-asset-type="selectedType || null"
          :active-query="appliedQuery"
          :filtered-total="assetTotal"
          :single-asset="singleExportAsset"
        />
      </template>
    </template>
  </div>
</template>
