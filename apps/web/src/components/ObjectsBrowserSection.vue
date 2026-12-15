<script setup lang="ts">
import { Refresh, Search } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { storeToRefs } from "pinia";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { type AssetObjectRecord, extractErrorMessage } from "@/api/client";
import ObjectDetailPanel from "@/components/ObjectDetailPanel.vue";
import { useInspectorStore } from "@/stores/inspector";
import { MIN_OBJECT_DETAIL_WIDTH, usePreferencesStore } from "@/stores/preferences";
import { formatBytes } from "@/utils/format";

const SEARCH_DEBOUNCE_MS = 300;
const NARROW_VIEWPORT_QUERY = "(max-width: 1023px)";

const props = defineProps<{
  workspaceId: string;
  snapshotId: string;
  indexedVersion?: string | null;
  containerId: number | null;
  containerLabel?: string | null;
  className: string;
  objectId: number | null;
}>();

const emit = defineEmits<{
  "update:containerId": [value: number | null];
  "update:containerLabel": [value: string | null];
  "update:className": [value: string];
  "update:objectId": [value: number | null];
}>();

const { t } = useI18n();
const inspectorStore = useInspectorStore();
const preferences = usePreferencesStore();
const {
  objects,
  objectsTotal,
  loadingObjects,
  objectClasses,
  loadingClasses,
  activeDependencies,
  loadingDependencies,
} = storeToRefs(inspectorStore);

const narrowMedia = window.matchMedia(NARROW_VIEWPORT_QUERY);
const isNarrowViewport = ref<boolean>(narrowMedia.matches);
const listPanelSize = ref<number | string | undefined>(undefined);
const detailPanelSize = ref<number | string>(preferences.objectDetailWidth);
const drawerVisible = ref<boolean>(false);

const searchInput = ref("");
const appliedQuery = ref("");
const currentPage = ref(1);
const pageSize = ref(50);
const listErrorMessage = ref("");
const detailErrorMessage = ref("");
const historyStack = ref<number[]>([]);

let searchTimer: ReturnType<typeof setTimeout> | null = null;

const hasFilters = computed(
  () => props.containerId !== null || props.className !== "" || appliedQuery.value.length > 0,
);

const resolvedContainerLabel = computed<string>(() => {
  if (props.containerId === null) {
    return "";
  }
  if (props.containerLabel) {
    return `#${props.containerId} · ${props.containerLabel}`;
  }
  const matched = objects.value.find((item) => item.container_id === props.containerId)?.source_vpath;
  if (matched) {
    return `#${props.containerId} · ${matched}`;
  }
  return `#${props.containerId}`;
});

const classOptions = computed(() => {
  const list = objectClasses.value.map((item) => ({
    value: item.class_name,
    label: `${item.class_name} (${item.count})`,
  }));
  if (props.className && !list.some((item) => item.value === props.className)) {
    list.unshift({ value: props.className, label: props.className });
  }
  return list;
});

function clearSearchTimer(): void {
  if (searchTimer !== null) {
    clearTimeout(searchTimer);
    searchTimer = null;
  }
}

function getRowClassName({ row }: { row: AssetObjectRecord }): string {
  return row.id === props.objectId ? "cursor-pointer object-row-active" : "cursor-pointer";
}

function formatObjectName(row: AssetObjectRecord): string {
  const trimmed = row.name.trim();
  return trimmed.length > 0 ? trimmed : t("inspector.objects.unnamedObject", { pathId: row.path_id });
}

async function loadObjectClasses(): Promise<void> {
  try {
    await inspectorStore.fetchObjectClasses(props.workspaceId, {
      snapshotId: props.snapshotId,
      containerId: props.containerId ?? undefined,
    });
  } catch {
    // Class list is an auxiliary filter enhancement; errors are non-blocking.
  }
}

async function loadObjects(): Promise<void> {
  listErrorMessage.value = "";
  try {
    await inspectorStore.fetchObjects(props.workspaceId, {
      snapshotId: props.snapshotId,
      containerId: props.containerId ?? undefined,
      className: props.className || undefined,
      query: appliedQuery.value || undefined,
      offset: (currentPage.value - 1) * pageSize.value,
      limit: pageSize.value,
    });
  } catch (error) {
    const msg = extractErrorMessage(error, t("common.unknownError"));
    listErrorMessage.value = msg;
    ElMessage.error(msg);
  }
}

async function loadObjectDependencies(targetId: number): Promise<void> {
  detailErrorMessage.value = "";
  try {
    await inspectorStore.fetchObjectDependencies(props.workspaceId, targetId, props.snapshotId);
  } catch (error) {
    const msg = extractErrorMessage(error, t("common.unknownError"));
    detailErrorMessage.value = msg;
    ElMessage.error(msg);
  }
}

function reloadFromFirstPage(): void {
  currentPage.value = 1;
  void loadObjects();
}

function applySearchImmediately(): void {
  clearSearchTimer();
  const next = searchInput.value.trim();
  if (next === appliedQuery.value && currentPage.value === 1) {
    void loadObjects();
    return;
  }
  appliedQuery.value = next;
  reloadFromFirstPage();
}

function handlePageChange(page: number): void {
  currentPage.value = page;
  void loadObjects();
}

function handlePageSizeChange(size: number): void {
  pageSize.value = size;
  currentPage.value = 1;
  void loadObjects();
}

function handleClearContainer(): void {
  emit("update:containerId", null);
  emit("update:containerLabel", null);
}

function handleRowClick(row: AssetObjectRecord): void {
  historyStack.value = [];
  if (props.objectId === row.id) {
    if (isNarrowViewport.value) {
      drawerVisible.value = true;
    }
    return;
  }
  emit("update:objectId", row.id);
  if (isNarrowViewport.value) {
    drawerVisible.value = true;
  }
}

function handleNavigateDependency(targetObjectId: number): void {
  if (props.objectId !== null && props.objectId !== targetObjectId) {
    historyStack.value = [...historyStack.value, props.objectId];
  }
  emit("update:objectId", targetObjectId);
  if (isNarrowViewport.value) {
    drawerVisible.value = true;
  }
}

function handleHistoryBack(): void {
  if (historyStack.value.length === 0) {
    return;
  }
  const previous = historyStack.value[historyStack.value.length - 1];
  historyStack.value = historyStack.value.slice(0, -1);
  if (previous !== undefined) {
    emit("update:objectId", previous);
  }
}

function handleClassSelectChange(nextClass: string): void {
  if (nextClass === props.className) {
    return;
  }
  emit("update:className", nextClass);
}

function handleFilterClass(className: string): void {
  if (props.className !== className) {
    emit("update:className", className);
  }
  if (isNarrowViewport.value) {
    drawerVisible.value = false;
  }
}

function handleFilterContainer(containerId: number, vpath: string | null): void {
  emit("update:containerId", containerId);
  emit("update:containerLabel", vpath);
  if (isNarrowViewport.value) {
    drawerVisible.value = false;
  }
}

function handleRetryDetail(): void {
  if (props.objectId !== null) {
    void loadObjectDependencies(props.objectId);
  }
}

function handleSplitterResizeEnd(_index: number, sizes: number[]): void {
  const rightSize = sizes[1];
  if (typeof rightSize === "number" && Number.isFinite(rightSize) && rightSize > 0) {
    preferences.setObjectDetailWidth(rightSize);
  }
}

const onNarrowMediaChange = (event: MediaQueryListEvent): void => {
  isNarrowViewport.value = event.matches;
  if (!event.matches) {
    drawerVisible.value = false;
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
    reloadFromFirstPage();
  }, SEARCH_DEBOUNCE_MS);
});

watch(
  () => preferences.objectDetailWidth,
  (nextWidth) => {
    detailPanelSize.value = nextWidth;
  },
);

watch(
  () => [props.workspaceId, props.snapshotId, props.indexedVersion, props.containerId, props.className] as const,
  ([wsId, snapId, indexed, containerId], oldValues) => {
    const contextChanged = !oldValues || oldValues[0] !== wsId || oldValues[1] !== snapId;
    if (contextChanged) {
      clearSearchTimer();
      searchInput.value = "";
      appliedQuery.value = "";
      historyStack.value = [];
    }
    const classScopeChanged =
      !oldValues ||
      oldValues[0] !== wsId ||
      oldValues[1] !== snapId ||
      oldValues[2] !== indexed ||
      oldValues[3] !== containerId;
    if (classScopeChanged) {
      void loadObjectClasses();
    }
    currentPage.value = 1;
    void loadObjects();
  },
  { immediate: true },
);

watch(
  () => [props.workspaceId, props.snapshotId, props.objectId] as const,
  ([_wsId, _snapId, nextObjectId]) => {
    if (nextObjectId === null) {
      inspectorStore.clearActiveObject();
      detailErrorMessage.value = "";
      drawerVisible.value = false;
      return;
    }
    if (isNarrowViewport.value) {
      drawerVisible.value = true;
    }
    void loadObjectDependencies(nextObjectId);
  },
  { immediate: true },
);

onMounted(() => {
  narrowMedia.addEventListener("change", onNarrowMediaChange);
});

onUnmounted(() => {
  clearSearchTimer();
  narrowMedia.removeEventListener("change", onNarrowMediaChange);
});
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col gap-3">
    <div
      class="flex shrink-0 flex-wrap items-center justify-between gap-3 rounded-md border border-[var(--el-border-color-light)] bg-[var(--el-bg-color)] px-3.5 py-2.5"
    >
      <div class="flex flex-wrap items-center gap-2.5">
        <el-tag
          v-if="containerId !== null"
          type="primary"
          effect="light"
          closable
          class="max-w-[300px]"
          @close="handleClearContainer"
        >
          <span class="block max-w-[260px] truncate" :title="resolvedContainerLabel">
            {{ t("inspector.objects.containerFilterTag", { label: resolvedContainerLabel }) }}
          </span>
        </el-tag>

        <el-input
          v-model="searchInput"
          class="w-[220px]! sm:w-[260px]!"
          :prefix-icon="Search"
          :placeholder="t('inspector.objects.searchPlaceholder')"
          clearable
          @keyup.enter="applySearchImmediately"
          @clear="applySearchImmediately"
        />

        <el-select
          :model-value="className"
          class="w-[210px]!"
          :placeholder="t('inspector.objects.allClasses')"
          :loading="loadingClasses"
          filterable
          clearable
          value-on-clear=""
          @update:model-value="handleClassSelectChange"
        >
          <el-option :label="t('inspector.objects.allClasses')" value="" />
          <el-option v-for="item in classOptions" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
      </div>

      <div class="flex items-center gap-2.5 text-sm text-[var(--el-text-color-secondary)]">
        <span>{{ t("inspector.objects.totalCount", { count: objectsTotal }) }}</span>
        <el-button size="small" :icon="Refresh" :loading="loadingObjects" @click="loadObjects">
          {{ t("common.refresh") }}
        </el-button>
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
                v-loading="loadingObjects"
                :data="objects"
                row-key="id"
                height="100%"
                stripe
                :row-class-name="getRowClassName"
                class="w-full"
                @row-click="handleRowClick"
              >
                <el-table-column :label="t('inspector.objects.columns.name')" min-width="170" show-overflow-tooltip>
                  <template #default="{ row }">
                    <span class="font-medium text-[var(--el-text-color-primary)]">
                      {{ formatObjectName(row) }}
                    </span>
                  </template>
                </el-table-column>

                <el-table-column :label="t('inspector.objects.columns.className')" width="140">
                  <template #default="{ row }">
                    <el-tag
                      size="small"
                      effect="plain"
                      class="cursor-pointer"
                      :title="t('inspector.objects.clickToFilterClass')"
                      @click.stop="handleFilterClass(row.class_name)"
                    >
                      {{ row.class_name }}
                    </el-tag>
                  </template>
                </el-table-column>

                <el-table-column :label="t('inspector.objects.columns.pathId')" width="115" show-overflow-tooltip>
                  <template #default="{ row }">
                    <code class="text-xs">{{ row.path_id }}</code>
                  </template>
                </el-table-column>

                <el-table-column
                  :label="t('inspector.objects.columns.sourceVpath')"
                  min-width="190"
                  show-overflow-tooltip
                >
                  <template #default="{ row }">
                    <code class="text-xs text-[var(--el-text-color-secondary)]">
                      {{ row.source_vpath ?? `#${row.container_id}` }}
                    </code>
                  </template>
                </el-table-column>

                <el-table-column :label="t('inspector.objects.columns.size')" width="95" align="right">
                  <template #default="{ row }">
                    <span class="font-mono text-xs">{{ formatBytes(row.byte_size ?? 0) }}</span>
                  </template>
                </el-table-column>

                <template #empty>
                  <el-empty
                    :image-size="64"
                    :description="hasFilters ? t('inspector.objects.emptyFiltered') : t('inspector.objects.empty')"
                  />
                </template>
              </el-table>
            </div>

            <div
              v-if="objectsTotal > 0"
              class="flex shrink-0 items-center justify-start border-t border-[var(--el-border-color-light)] px-3 py-2"
            >
              <el-pagination
                :current-page="currentPage"
                :page-size="pageSize"
                :page-sizes="[25, 50, 100, 200]"
                :total="objectsTotal"
                background
                size="small"
                :layout="isNarrowViewport ? 'total, prev, pager, next' : 'total, sizes, prev, pager, next'"
                @current-change="handlePageChange"
                @size-change="handlePageSizeChange"
              />
            </div>
          </div>
        </el-splitter-panel>

        <el-splitter-panel
          v-if="!isNarrowViewport"
          v-model:size="detailPanelSize"
          :min="MIN_OBJECT_DETAIL_WIDTH"
          max="65%"
          collapsible
        >
          <ObjectDetailPanel
            :dependencies="activeDependencies"
            :loading="loadingDependencies"
            :error-message="detailErrorMessage"
            :can-go-back="historyStack.length > 0"
            @retry="handleRetryDetail"
            @go-back="handleHistoryBack"
            @select-object="handleNavigateDependency"
            @filter-class="handleFilterClass"
            @filter-container="handleFilterContainer"
          />
        </el-splitter-panel>
      </el-splitter>
    </div>

    <el-drawer
      v-if="isNarrowViewport"
      v-model="drawerVisible"
      :with-header="false"
      direction="rtl"
      size="min(500px, 92vw)"
      :resizable="{ minSize: MIN_OBJECT_DETAIL_WIDTH, maxSize: '92%' }"
      body-class="p-0! h-full overflow-hidden"
    >
      <ObjectDetailPanel
        :dependencies="activeDependencies"
        :loading="loadingDependencies"
        :error-message="detailErrorMessage"
        :can-go-back="historyStack.length > 0"
        closable
        @retry="handleRetryDetail"
        @go-back="handleHistoryBack"
        @select-object="handleNavigateDependency"
        @filter-class="handleFilterClass"
        @filter-container="handleFilterContainer"
        @close="drawerVisible = false"
      />
    </el-drawer>
  </div>
</template>

<style scoped>
:deep(.el-table__body tr.object-row-active > td.el-table__cell),
:deep(.el-table__body tr.object-row-active.el-table__row--striped > td.el-table__cell) {
  background-color: var(--el-color-primary-light-9);
}
</style>
