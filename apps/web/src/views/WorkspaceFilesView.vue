<script setup lang="ts">
import {
  ArrowUp,
  Collection,
  CopyDocument,
  Document,
  Folder,
  Operation,
  Position,
  Refresh,
  Search,
} from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { storeToRefs } from "pinia";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { extractErrorMessage, type SnapshotRecord, type VfsNodeItem, type VfsSearchField } from "@/api/client";
import ScanWorkspaceDialog from "@/components/ScanWorkspaceDialog.vue";
import VfsTreePanel from "@/components/VfsTreePanel.vue";
import { MIN_VFS_TREE_WIDTH, usePreferencesStore } from "@/stores/preferences";
import { useRealtimeStore } from "@/stores/realtime";
import { useVfsStore } from "@/stores/vfs";
import { useWorkspacesStore } from "@/stores/workspaces";
import { formatBytes } from "@/utils/format";

const SEARCH_DEBOUNCE_MS = 300;
const NARROW_VIEWPORT_QUERY = "(max-width: 1023px)";

const props = defineProps<{
  workspaceId: string;
}>();

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const workspacesStore = useWorkspacesStore();
const vfsStore = useVfsStore();
const realtimeStore = useRealtimeStore();
const preferences = usePreferencesStore();

const {
  currentWorkspace,
  currentSnapshots,
  loadingDetail: loadingWorkspace,
  detailState,
} = storeToRefs(workspacesStore);
const { items: vfsItems, total: vfsTotal, loadingList } = storeToRefs(vfsStore);

const narrowMedia = window.matchMedia(NARROW_VIEWPORT_QUERY);
const isNarrowViewport = ref<boolean>(narrowMedia.matches);
const treePanelSize = ref<number | string>(preferences.vfsTreeWidth);
const listPanelSize = ref<number | string | undefined>(undefined);
const treeDrawerVisible = ref<boolean>(false);
const treeReloadKey = ref<number>(0);

const workspaceErrorMessage = ref("");
const listErrorMessage = ref("");
const scanDialogVisible = ref(false);

const selectedSnapshotId = ref<string | null>(null);
const currentPath = ref<string>("");
const searchInput = ref("");
const appliedQuery = ref("");
const searchField = ref<VfsSearchField>("path");
const currentPage = ref(1);
const pageSize = ref(50);

let searchTimer: ReturnType<typeof setTimeout> | null = null;

const workspace = computed(() => (currentWorkspace.value?.id === props.workspaceId ? currentWorkspace.value : null));
const activeWorkspaceJob = computed(() => realtimeStore.activeJobForWorkspace(props.workspaceId));
const workspaceBusy = computed(() => activeWorkspaceJob.value !== null);
const hasMounts = computed(() => (workspace.value?.mounts?.length ?? 0) > 0);
const hasMultipleMounts = computed(() => (workspace.value?.mounts?.length ?? 0) > 1);

const selectedSnapshot = computed<SnapshotRecord | null>(() => {
  if (!selectedSnapshotId.value) {
    return null;
  }
  return currentSnapshots.value.find((item) => item.id === selectedSnapshotId.value) ?? null;
});

const isSnapshotIndexed = computed(() => Boolean(selectedSnapshot.value?.indexed_at));
const isSearchMode = computed(() => appliedQuery.value.length > 0);

const scanDisabledReason = computed(() => {
  if (workspaceBusy.value) {
    return t("overview.scanDisabledBusy");
  }
  if (!hasMounts.value) {
    return t("overview.scanDisabledNoMounts");
  }
  return "";
});

const breadcrumbItems = computed<Array<{ label: string; path: string }>>(() => {
  const crumbs: Array<{ label: string; path: string }> = [{ label: t("files.rootDirectory"), path: "" }];
  if (!currentPath.value) {
    return crumbs;
  }
  const parts = currentPath.value.split("/").filter(Boolean);
  let acc = "";
  for (const part of parts) {
    acc = acc ? `${acc}/${part}` : part;
    crumbs.push({ label: part, path: acc });
  }
  return crumbs;
});

const parentPath = computed<string | null>(() => {
  if (!currentPath.value) {
    return null;
  }
  const lastSlash = currentPath.value.lastIndexOf("/");
  return lastSlash === -1 ? "" : currentPath.value.slice(0, lastSlash);
});

function normalizeRoutePath(raw: unknown): string {
  if (typeof raw !== "string") {
    return "";
  }
  return raw
    .replaceAll("\\", "/")
    .split("/")
    .filter((part) => part.length > 0)
    .join("/");
}

function formatSnapshotOptionLabel(snapshot: SnapshotRecord): string {
  const base = snapshot.label ? `${snapshot.label} (${snapshot.id})` : snapshot.id;
  const flags: string[] = [];
  if (snapshot.is_active) {
    flags.push(t("overview.snapshotActive"));
  }
  flags.push(snapshot.indexed_at ? t("overview.snapshotIndexed") : t("overview.snapshotNotIndexed"));
  return `${base} · ${flags.join(" / ")}`;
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

function clearSearchTimer(): void {
  if (searchTimer !== null) {
    clearTimeout(searchTimer);
    searchTimer = null;
  }
}

function clearSearchState(): void {
  clearSearchTimer();
  searchInput.value = "";
  appliedQuery.value = "";
}

function navigateToLocation(snapshotId: string | null, path: string): void {
  const normalized = normalizeRoutePath(path);
  const nextQuery: Record<string, string> = {};
  if (snapshotId) {
    nextQuery.snapshot = snapshotId;
  }
  if (normalized) {
    nextQuery.path = normalized;
  }

  const currentSnapshotQuery = typeof route.query.snapshot === "string" ? route.query.snapshot : undefined;
  const currentPathQuery = normalizeRoutePath(route.query.path);
  if (currentSnapshotQuery === nextQuery.snapshot && currentPathQuery === normalized) {
    return;
  }
  void router.replace({
    name: "workspace-files",
    params: { workspaceId: props.workspaceId },
    query: nextQuery,
  });
}

function handleSplitterResizeEnd(_index: number, sizes: number[]): void {
  const leftWidth = sizes[0];
  if (typeof leftWidth === "number" && leftWidth >= MIN_VFS_TREE_WIDTH) {
    preferences.setVfsTreeWidth(leftWidth);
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

async function loadEntries(): Promise<void> {
  const snapshot = selectedSnapshot.value;
  if (!workspace.value || !snapshot) {
    vfsStore.resetList();
    return;
  }

  listErrorMessage.value = "";
  try {
    const offset = (currentPage.value - 1) * pageSize.value;
    if (isSearchMode.value) {
      await vfsStore.searchEntries(props.workspaceId, {
        snapshot_id: snapshot.id,
        query: appliedQuery.value,
        field: searchField.value,
        offset,
        limit: pageSize.value,
      });
    } else {
      await vfsStore.fetchList(props.workspaceId, {
        snapshot_id: snapshot.id,
        path: currentPath.value,
        offset,
        limit: pageSize.value,
      });
    }
  } catch (error) {
    const msg = extractErrorMessage(error, t("common.unknownError"));
    listErrorMessage.value = msg;
    ElMessage.error(msg);
  }
}

function handleSnapshotChange(snapshotId: string): void {
  if (snapshotId === selectedSnapshotId.value) {
    return;
  }
  clearSearchState();
  currentPage.value = 1;
  navigateToLocation(snapshotId, "");
}

function handleTreeSelect(path: string): void {
  treeDrawerVisible.value = false;
  handleNavigatePath(path);
}

function handleNavigatePath(path: string): void {
  const normalized = normalizeRoutePath(path);
  const wasSearching = isSearchMode.value;
  clearSearchState();

  if (normalized !== currentPath.value) {
    currentPage.value = 1;
    navigateToLocation(selectedSnapshotId.value, normalized);
  } else if (wasSearching) {
    currentPage.value = 1;
    void loadEntries();
  }
}

function getRowClassName({ row }: { row: VfsNodeItem }): string {
  return row.entry_type === "folder" ? "cursor-pointer" : "";
}

function handleRowClick(row: VfsNodeItem): void {
  if (row.entry_type === "folder") {
    handleNavigatePath(row.path);
  }
}

function handleLocateParent(row: VfsNodeItem): void {
  handleNavigatePath(row.parent_path ?? "");
}

function handleExitSearch(): void {
  if (!searchInput.value && !appliedQuery.value) {
    return;
  }
  clearSearchState();
  currentPage.value = 1;
  void loadEntries();
}

function applySearchImmediately(): void {
  clearSearchTimer();
  const next = searchInput.value.trim();
  if (appliedQuery.value !== next) {
    appliedQuery.value = next;
    currentPage.value = 1;
    void loadEntries();
  }
}

function handleSearchFieldChange(): void {
  if (isSearchMode.value) {
    currentPage.value = 1;
    void loadEntries();
  }
}

function handleRefresh(): void {
  treeReloadKey.value++;
  void loadEntries();
}

function handlePageChange(): void {
  void loadEntries();
}

function handlePageSizeChange(): void {
  currentPage.value = 1;
  void loadEntries();
}

async function copyVirtualPath(path: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(path);
    ElMessage.success(t("files.pathCopiedToast"));
  } catch {
    ElMessage.error(t("files.pathCopyFailedToast"));
  }
}

function openInAssetsView(row: VfsNodeItem): void {
  if (!selectedSnapshotId.value || !isSnapshotIndexed.value) {
    return;
  }
  void router.push({
    name: "workspace-assets",
    params: { workspaceId: props.workspaceId },
    query: {
      snapshot: selectedSnapshotId.value,
      q: row.path,
    },
  });
}

function goToOverview(): void {
  void router.push({ name: "workspace-overview", params: { workspaceId: props.workspaceId } });
}

const onNarrowMediaChange = (event: MediaQueryListEvent): void => {
  isNarrowViewport.value = event.matches;
  listPanelSize.value = undefined;
  if (!event.matches) {
    treeDrawerVisible.value = false;
    treePanelSize.value = preferences.vfsTreeWidth;
  }
};

watch(searchInput, (value) => {
  clearSearchTimer();
  const trimmed = value.trim();
  if (trimmed === appliedQuery.value) {
    return;
  }
  searchTimer = setTimeout(() => {
    searchTimer = null;
    appliedQuery.value = trimmed;
    currentPage.value = 1;
    void loadEntries();
  }, SEARCH_DEBOUNCE_MS);
});

watch(
  () => props.workspaceId,
  (id) => {
    clearSearchState();
    selectedSnapshotId.value = null;
    currentPath.value = normalizeRoutePath(route.query.path);
    searchField.value = "path";
    currentPage.value = 1;
    treeDrawerVisible.value = false;
    listErrorMessage.value = "";
    vfsStore.resetList();
    void loadWorkspace(id);
  },
  { immediate: true },
);

watch(
  [() => workspace.value?.id ?? null, () => currentSnapshots.value, () => route.query.snapshot, () => route.query.path],
  ([wsId, snapshots, , rawPath]) => {
    if (!wsId) {
      return;
    }
    const nextSnapshotId = resolveDefaultSnapshotId(snapshots);
    const nextPath = normalizeRoutePath(rawPath);

    if (nextSnapshotId !== selectedSnapshotId.value) {
      clearSearchState();
      selectedSnapshotId.value = nextSnapshotId;
      currentPath.value = nextPath;
      currentPage.value = 1;
      treeDrawerVisible.value = false;
      return;
    }

    if (nextPath !== currentPath.value) {
      clearSearchState();
      currentPath.value = nextPath;
      currentPage.value = 1;
    }
  },
  { immediate: true },
);

watch(
  [() => selectedSnapshot.value?.id ?? null, () => currentPath.value],
  ([snapshotId]) => {
    if (snapshotId) {
      void loadEntries();
    } else {
      vfsStore.resetList();
      treeDrawerVisible.value = false;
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
  vfsStore.resetList();
});
</script>

<template>
  <div v-loading="loadingWorkspace" class="flex h-full min-h-0 flex-col gap-3">
    <div class="flex shrink-0 flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-center gap-3">
        <h1 class="m-0 text-xl font-semibold text-[var(--el-text-color-primary)]">
          {{ t("files.title") }}
        </h1>
        <el-select
          v-if="workspace && currentSnapshots.length > 0"
          :model-value="selectedSnapshotId ?? undefined"
          class="w-[280px]! sm:w-[320px]!"
          size="default"
          :placeholder="t('files.snapshotPlaceholder')"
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

      <div v-if="workspace && selectedSnapshot" class="flex flex-wrap items-center gap-2">
        <el-button v-if="isNarrowViewport" :icon="Operation" @click="treeDrawerVisible = true">
          {{ t("files.openTreeButton") }}
        </el-button>

        <el-select v-model="searchField" class="w-[110px]!" @change="handleSearchFieldChange">
          <el-option value="path" :label="t('files.searchFields.path')" />
          <el-option value="name" :label="t('files.searchFields.name')" />
        </el-select>

        <el-input
          v-model="searchInput"
          :placeholder="searchField === 'path' ? t('files.searchPathPlaceholder') : t('files.searchNamePlaceholder')"
          :prefix-icon="Search"
          clearable
          class="w-[240px]! sm:w-[280px]!"
          @keyup.enter="applySearchImmediately"
          @clear="applySearchImmediately"
        />

        <el-button :icon="Refresh" :loading="loadingList" @click="handleRefresh">
          {{ t("common.refresh") }}
        </el-button>
      </div>
    </div>

    <el-result
      v-if="!loadingWorkspace && detailState === 'not_found'"
      icon="warning"
      :title="t('overview.notFoundTitle')"
      :sub-title="t('overview.notFoundDescription')"
    >
      <template #extra>
        <el-button type="primary" @click="router.push({ name: 'workspaces' })">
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
        <div class="flex items-center justify-center gap-2">
          <el-button type="primary" :icon="Refresh" @click="loadWorkspace(workspaceId)">
            {{ t("common.retry") }}
          </el-button>
          <el-button @click="goToOverview">
            {{ t("files.backToOverview") }}
          </el-button>
        </div>
      </template>
    </el-result>

    <template v-else-if="workspace">
      <div
        v-if="currentSnapshots.length === 0"
        class="flex flex-1 items-center justify-center rounded border border-[var(--el-border-color-light)] bg-[var(--el-bg-color)]"
      >
        <el-empty :description="t('files.noSnapshotsEmpty')">
          <div class="flex flex-wrap items-center justify-center gap-2">
            <el-tooltip :disabled="!scanDisabledReason" :content="scanDisabledReason" placement="top">
              <span>
                <el-button
                  type="primary"
                  :icon="Search"
                  :disabled="!hasMounts || workspaceBusy"
                  @click="scanDialogVisible = true"
                >
                  {{ t("overview.scanButton") }}
                </el-button>
              </span>
            </el-tooltip>
            <el-button @click="goToOverview">
              {{ t("files.backToOverview") }}
            </el-button>
          </div>
        </el-empty>
      </div>

      <template v-else-if="selectedSnapshot">
        <el-alert
          v-if="listErrorMessage"
          type="error"
          :title="listErrorMessage"
          :closable="false"
          show-icon
          class="shrink-0"
        />

        <div class="min-h-0 flex-1">
          <el-splitter
            class="h-full overflow-hidden rounded-md border border-[var(--el-border-color-light)] bg-[var(--el-bg-color)]"
            lazy
            @resize-end="handleSplitterResizeEnd"
          >
            <el-splitter-panel
              v-if="!isNarrowViewport"
              v-model:size="treePanelSize"
              collapsible
              :min="MIN_VFS_TREE_WIDTH"
              class="min-h-0 overflow-hidden!"
            >
              <VfsTreePanel
                :workspace-id="workspaceId"
                :snapshot-id="selectedSnapshot.id"
                :current-path="currentPath"
                :reload-key="treeReloadKey"
                @select="handleTreeSelect"
              />
            </el-splitter-panel>

            <el-splitter-panel
              v-model:size="listPanelSize"
              :min="isNarrowViewport ? 0 : 360"
              class="min-h-0 overflow-hidden!"
            >
              <div class="flex h-full min-h-0 flex-col overflow-hidden">
                <div
                  v-if="isSearchMode"
                  class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--el-border-color-lighter)] bg-[var(--el-fill-color-lighter)] px-3 py-2 text-xs"
                >
                  <span class="text-[var(--el-text-color-regular)]">
                    {{
                      t("files.searchSummary", {
                        field: t(`files.searchFields.${searchField}`),
                        query: appliedQuery,
                        count: vfsTotal,
                      })
                    }}
                  </span>
                  <el-button link type="primary" size="small" @click="handleExitSearch">
                    {{ t("files.exitSearch") }}
                  </el-button>
                </div>

                <div
                  v-else
                  class="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--el-border-color-lighter)] px-3 py-2"
                >
                  <div class="flex min-w-0 flex-1 items-center gap-2 overflow-x-auto">
                    <el-button
                      size="small"
                      text
                      :icon="ArrowUp"
                      :disabled="parentPath === null"
                      :title="t('files.upDirectory')"
                      :aria-label="t('files.upDirectory')"
                      @click="parentPath !== null && handleNavigatePath(parentPath)"
                    />

                    <el-breadcrumb separator="/" class="whitespace-nowrap text-sm">
                      <el-breadcrumb-item v-for="(crumb, index) in breadcrumbItems" :key="crumb.path">
                        <span
                          v-if="index === breadcrumbItems.length - 1"
                          class="font-medium text-[var(--el-text-color-primary)]"
                        >
                          {{ crumb.label }}
                        </span>
                        <button
                          v-else
                          type="button"
                          class="cursor-pointer border-0 bg-transparent p-0 text-inherit transition-colors hover:text-[var(--el-color-primary)]"
                          @click="handleNavigatePath(crumb.path)"
                        >
                          {{ crumb.label }}
                        </button>
                      </el-breadcrumb-item>
                    </el-breadcrumb>
                  </div>

                  <span class="shrink-0 text-xs text-[var(--el-text-color-secondary)]">
                    {{ t("files.itemCount", { count: vfsTotal }) }}
                  </span>
                </div>

                <div class="min-h-0 flex-1 overflow-hidden">
                  <el-table
                    v-loading="loadingList"
                    :data="vfsItems"
                    row-key="id"
                    height="100%"
                    class="w-full"
                    :row-class-name="getRowClassName"
                    @row-click="handleRowClick"
                  >
                    <el-table-column :label="t('files.columns.name')" min-width="260">
                      <template #default="{ row }">
                        <div class="flex min-w-0 items-center gap-2">
                          <el-icon
                            class="shrink-0"
                            :class="
                              row.entry_type === 'folder'
                                ? 'text-[var(--el-color-primary)]'
                                : 'text-[var(--el-text-color-secondary)]'
                            "
                          >
                            <Folder v-if="row.entry_type === 'folder'" />
                            <Document v-else />
                          </el-icon>
                          <div class="min-w-0 flex-1">
                            <div
                              class="truncate text-sm text-[var(--el-text-color-primary)]"
                              :class="{ 'font-medium': row.entry_type === 'folder' }"
                              :title="row.name"
                            >
                              {{ row.name }}
                            </div>
                            <div
                              v-if="isSearchMode"
                              class="truncate font-mono text-xs text-[var(--el-text-color-secondary)]"
                              :title="row.path"
                            >
                              {{ row.path }}
                            </div>
                          </div>
                        </div>
                      </template>
                    </el-table-column>

                    <el-table-column :label="t('files.columns.sizeOrItems')" width="130" align="right">
                      <template #default="{ row }">
                        <span class="text-xs text-[var(--el-text-color-secondary)]">
                          {{
                            row.entry_type === "folder"
                              ? t("files.folderChildrenCount", { count: row.children_count })
                              : formatBytes(row.size)
                          }}
                        </span>
                      </template>
                    </el-table-column>

                    <el-table-column
                      v-if="hasMultipleMounts"
                      prop="layer_priority"
                      :label="t('files.columns.layerPriority')"
                      width="110"
                      align="right"
                    />

                    <el-table-column
                      :label="t('files.columns.actions')"
                      :width="isSearchMode ? 240 : 185"
                      align="right"
                    >
                      <template #default="{ row }">
                        <div class="flex items-center justify-end gap-1">
                          <el-button
                            v-if="isSearchMode"
                            link
                            type="primary"
                            size="small"
                            :icon="Position"
                            @click.stop="handleLocateParent(row)"
                          >
                            {{ t("files.locateFolderButton") }}
                          </el-button>
                          <el-button
                            v-if="row.entry_type === 'file' && isSnapshotIndexed"
                            link
                            type="success"
                            size="small"
                            :icon="Collection"
                            @click.stop="openInAssetsView(row)"
                          >
                            {{ t("files.findAssetsButton") }}
                          </el-button>
                          <el-button
                            link
                            type="info"
                            size="small"
                            :icon="CopyDocument"
                            @click.stop="copyVirtualPath(row.path)"
                          >
                            {{ t("files.copyPathButton") }}
                          </el-button>
                        </div>
                      </template>
                    </el-table-column>

                    <template #empty>
                      <el-empty
                        :image-size="64"
                        :description="isSearchMode ? t('files.emptySearchResult') : t('files.emptyDirectory')"
                      />
                    </template>
                  </el-table>
                </div>

                <div
                  class="flex shrink-0 items-center justify-start border-t border-[var(--el-border-color-light)] px-3 py-2"
                >
                  <el-pagination
                    v-model:current-page="currentPage"
                    v-model:page-size="pageSize"
                    :total="vfsTotal"
                    :page-sizes="[20, 50, 100, 200]"
                    :layout="isNarrowViewport ? 'total, prev, pager, next' : 'total, sizes, prev, pager, next'"
                    size="small"
                    background
                    @current-change="handlePageChange"
                    @size-change="handlePageSizeChange"
                  />
                </div>
              </div>
            </el-splitter-panel>
          </el-splitter>
        </div>

        <el-drawer
          v-if="isNarrowViewport"
          v-model="treeDrawerVisible"
          :title="t('files.treeTitle')"
          direction="ltr"
          size="300px"
        >
          <div class="h-full min-h-0">
            <VfsTreePanel
              :workspace-id="workspaceId"
              :snapshot-id="selectedSnapshot.id"
              :current-path="currentPath"
              :reload-key="treeReloadKey"
              @select="handleTreeSelect"
            />
          </div>
        </el-drawer>
      </template>

      <ScanWorkspaceDialog v-model="scanDialogVisible" :workspace-id="workspaceId" />
    </template>
  </div>
</template>
