<script setup lang="ts">
import { CopyDocument, Refresh, Search } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { storeToRefs } from "pinia";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { type ContainerRecord, type ContainerStatus, type ContainerType, extractErrorMessage } from "@/api/client";
import ContainerDetailPanel from "@/components/ContainerDetailPanel.vue";
import { useInspectorStore } from "@/stores/inspector";
import { MIN_OBJECT_DETAIL_WIDTH, usePreferencesStore } from "@/stores/preferences";
import { copyTextWithToast } from "@/utils/clipboard";

const SEARCH_DEBOUNCE_MS = 300;
const NARROW_VIEWPORT_QUERY = "(max-width: 1023px)";
const CONTAINER_STATUSES: ContainerStatus[] = ["ok", "failed"];
const CONTAINER_TYPES: ContainerType[] = ["unity_ab", "raw_file", "unknown"];

const props = defineProps<{
  workspaceId: string;
  snapshotId: string;
  indexedVersion?: string | null;
}>();

const emit = defineEmits<{
  inspectObjects: [container: ContainerRecord, className?: string];
}>();

const { t } = useI18n();
const inspectorStore = useInspectorStore();
const preferences = usePreferencesStore();
const { containers, containersTotal, loadingContainers, containerClasses, loadingContainerClasses } =
  storeToRefs(inspectorStore);

const narrowMedia = window.matchMedia(NARROW_VIEWPORT_QUERY);
const isNarrowViewport = ref<boolean>(narrowMedia.matches);
const listPanelSize = ref<number | string | undefined>(undefined);
const detailPanelSize = ref<number | string>(preferences.objectDetailWidth);
const drawerVisible = ref<boolean>(false);

const searchInput = ref("");
const appliedQuery = ref("");
const selectedStatus = ref<ContainerStatus | "">("");
const selectedType = ref<ContainerType | "">("");
const currentPage = ref(1);
const pageSize = ref(50);
const listErrorMessage = ref("");
const selectedContainer = ref<ContainerRecord | null>(null);

let searchTimer: ReturnType<typeof setTimeout> | null = null;

const hasFilters = computed(
  () => appliedQuery.value.length > 0 || selectedStatus.value !== "" || selectedType.value !== "",
);

const selectedRowKey = computed(() => (selectedContainer.value ? getRowKey(selectedContainer.value) : null));

function clearSearchTimer(): void {
  if (searchTimer !== null) {
    clearTimeout(searchTimer);
    searchTimer = null;
  }
}

function getRowKey(row: ContainerRecord): string {
  return `${row.id}:${row.virtual_file_id ?? row.vpath ?? ""}`;
}

function getRowClassName({ row }: { row: ContainerRecord }): string {
  return getRowKey(row) === selectedRowKey.value ? "cursor-pointer container-row-active" : "cursor-pointer";
}

function copyText(value: string): void {
  void copyTextWithToast(value, t("inspector.copiedToast"), t("inspector.copyFailedToast"));
}

async function loadSelectedContainerClasses(container: ContainerRecord): Promise<void> {
  if ((container.object_count ?? 0) === 0) {
    inspectorStore.clearContainerClasses();
    return;
  }
  try {
    await inspectorStore.fetchContainerClasses(props.workspaceId, {
      snapshotId: props.snapshotId,
      containerId: container.id,
    });
  } catch {
    // Class breakdown is supplementary; keep container details usable if it fails.
  }
}

async function loadContainers(): Promise<void> {
  listErrorMessage.value = "";
  try {
    await inspectorStore.fetchContainers(props.workspaceId, {
      snapshotId: props.snapshotId,
      status: selectedStatus.value || undefined,
      containerType: selectedType.value || undefined,
      query: appliedQuery.value || undefined,
      offset: (currentPage.value - 1) * pageSize.value,
      limit: pageSize.value,
    });
    if (selectedContainer.value) {
      const refreshed = containers.value.find((item) => getRowKey(item) === selectedRowKey.value);
      if (refreshed) {
        selectedContainer.value = refreshed;
      }
    }
  } catch (error) {
    const msg = extractErrorMessage(error, t("common.unknownError"));
    listErrorMessage.value = msg;
    ElMessage.error(msg);
  }
}

function reloadFromFirstPage(): void {
  currentPage.value = 1;
  void loadContainers();
}

function applySearchImmediately(): void {
  clearSearchTimer();
  const next = searchInput.value.trim();
  if (next === appliedQuery.value && currentPage.value === 1) {
    void loadContainers();
    return;
  }
  appliedQuery.value = next;
  reloadFromFirstPage();
}

function handlePageChange(page: number): void {
  currentPage.value = page;
  void loadContainers();
}

function handlePageSizeChange(size: number): void {
  pageSize.value = size;
  currentPage.value = 1;
  void loadContainers();
}

function handleRowClick(row: ContainerRecord): void {
  const alreadySelected = selectedRowKey.value === getRowKey(row);
  selectedContainer.value = row;
  if (isNarrowViewport.value) {
    drawerVisible.value = true;
  }
  if (!alreadySelected) {
    void loadSelectedContainerClasses(row);
  }
}

function handleInspectObjects(container: ContainerRecord, className?: string): void {
  drawerVisible.value = false;
  emit("inspectObjects", container, className);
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
  () => [props.workspaceId, props.snapshotId, props.indexedVersion] as const,
  ([wsId, snapId], oldValues) => {
    const snapshotChanged = !oldValues || oldValues[0] !== wsId || oldValues[1] !== snapId;
    if (snapshotChanged) {
      clearSearchTimer();
      searchInput.value = "";
      appliedQuery.value = "";
      selectedStatus.value = "";
      selectedType.value = "";
    }
    selectedContainer.value = null;
    drawerVisible.value = false;
    inspectorStore.clearContainerClasses();
    currentPage.value = 1;
    void loadContainers();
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
        <el-input
          v-model="searchInput"
          class="w-[240px]! sm:w-[280px]!"
          :prefix-icon="Search"
          :placeholder="t('inspector.containers.searchPlaceholder')"
          clearable
          @keyup.enter="applySearchImmediately"
          @clear="applySearchImmediately"
        />

        <el-select
          v-model="selectedStatus"
          class="w-[130px]!"
          :placeholder="t('inspector.containers.allStatuses')"
          clearable
          value-on-clear=""
          @change="reloadFromFirstPage"
        >
          <el-option :label="t('inspector.containers.allStatuses')" value="" />
          <el-option
            v-for="status in CONTAINER_STATUSES"
            :key="status"
            :label="t(`inspector.containers.status.${status}`)"
            :value="status"
          />
        </el-select>

        <el-select
          v-model="selectedType"
          class="w-[155px]!"
          :placeholder="t('inspector.containers.allTypes')"
          clearable
          value-on-clear=""
          @change="reloadFromFirstPage"
        >
          <el-option :label="t('inspector.containers.allTypes')" value="" />
          <el-option
            v-for="ctype in CONTAINER_TYPES"
            :key="ctype"
            :label="t(`inspector.containers.type.${ctype}`)"
            :value="ctype"
          />
        </el-select>
      </div>

      <div class="flex items-center gap-2.5 text-sm text-[var(--el-text-color-secondary)]">
        <span>{{ t("inspector.containers.totalCount", { count: containersTotal }) }}</span>
        <el-button size="small" :icon="Refresh" :loading="loadingContainers" @click="loadContainers">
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
                v-loading="loadingContainers"
                :data="containers"
                :row-key="getRowKey"
                :row-class-name="getRowClassName"
                height="100%"
                stripe
                class="w-full"
                @row-click="handleRowClick"
              >
                <el-table-column :label="t('inspector.containers.columns.vpath')" min-width="220" show-overflow-tooltip>
                  <template #default="{ row }">
                    <code class="text-xs text-[var(--el-text-color-primary)]">
                      {{ row.vpath ?? `#${row.id}` }}
                    </code>
                  </template>
                </el-table-column>

                <el-table-column :label="t('inspector.containers.columns.type')" width="120">
                  <template #default="{ row }">
                    <el-tag size="small" effect="plain" :type="row.container_type === 'unity_ab' ? 'primary' : 'info'">
                      {{ t(`inspector.containers.type.${row.container_type}`) }}
                    </el-tag>
                  </template>
                </el-table-column>

                <el-table-column :label="t('inspector.containers.columns.status')" width="90">
                  <template #default="{ row }">
                    <el-tag size="small" effect="light" :type="row.status === 'ok' ? 'success' : 'danger'">
                      {{ t(`inspector.containers.status.${row.status}`) }}
                    </el-tag>
                  </template>
                </el-table-column>

                <el-table-column :label="t('inspector.containers.columns.objects')" width="85" align="right">
                  <template #default="{ row }">
                    <span class="font-mono text-xs">{{ row.object_count ?? 0 }}</span>
                  </template>
                </el-table-column>

                <el-table-column
                  :label="t('inspector.containers.columns.actions')"
                  width="140"
                  align="right"
                  fixed="right"
                >
                  <template #default="{ row }">
                    <div class="flex items-center justify-end gap-1">
                      <el-button
                        v-if="row.vpath"
                        link
                        size="small"
                        :icon="CopyDocument"
                        :title="t('inspector.copyPath')"
                        @click.stop="copyText(row.vpath)"
                      />
                      <el-button
                        link
                        type="primary"
                        size="small"
                        :disabled="(row.object_count ?? 0) === 0"
                        @click.stop="handleInspectObjects(row)"
                      >
                        {{ t("inspector.containers.viewObjects") }}
                      </el-button>
                    </div>
                  </template>
                </el-table-column>

                <template #empty>
                  <el-empty
                    :image-size="64"
                    :description="
                      hasFilters ? t('inspector.containers.emptyFiltered') : t('inspector.containers.empty')
                    "
                  />
                </template>
              </el-table>
            </div>

            <div
              v-if="containersTotal > 0"
              class="flex shrink-0 items-center justify-start border-t border-[var(--el-border-color-light)] px-3 py-2"
            >
              <el-pagination
                :current-page="currentPage"
                :page-size="pageSize"
                :page-sizes="[25, 50, 100, 200]"
                :total="containersTotal"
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
          <ContainerDetailPanel
            :container="selectedContainer"
            :class-breakdown="containerClasses"
            :loading-classes="loadingContainerClasses"
            @inspect-objects="handleInspectObjects"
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
      <ContainerDetailPanel
        :container="selectedContainer"
        :class-breakdown="containerClasses"
        :loading-classes="loadingContainerClasses"
        closable
        @inspect-objects="handleInspectObjects"
        @close="drawerVisible = false"
      />
    </el-drawer>
  </div>
</template>

<style scoped>
:deep(.el-table__body tr.container-row-active > td.el-table__cell),
:deep(.el-table__body tr.container-row-active.el-table__row--striped > td.el-table__cell) {
  background-color: var(--el-color-primary-light-9);
}
</style>
