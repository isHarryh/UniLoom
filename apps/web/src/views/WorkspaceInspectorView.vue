<script setup lang="ts">
import { Refresh } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { storeToRefs } from "pinia";
import { computed, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { type ContainerRecord, extractErrorMessage, type SnapshotRecord } from "@/api/client";
import ContainersTableSection from "@/components/ContainersTableSection.vue";
import ObjectsBrowserSection from "@/components/ObjectsBrowserSection.vue";
import { useInspectorStore } from "@/stores/inspector";
import { useRealtimeStore } from "@/stores/realtime";
import { useWorkspacesStore } from "@/stores/workspaces";

type InspectorTab = "containers" | "objects";

const props = defineProps<{
  workspaceId: string;
}>();

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const workspacesStore = useWorkspacesStore();
const inspectorStore = useInspectorStore();
const realtimeStore = useRealtimeStore();

const {
  currentWorkspace,
  currentSnapshots,
  loadingDetail: loadingWorkspace,
  detailState,
} = storeToRefs(workspacesStore);

const workspaceErrorMessage = ref("");
const selectedSnapshotId = ref<string | null>(null);
const activeTab = ref<InspectorTab>("containers");
const activeContainerId = ref<number | null>(null);
const activeContainerLabel = ref<string | null>(null);
const activeClassName = ref<string>("");
const activeObjectId = ref<number | null>(null);
const indexingSnapshot = ref(false);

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

const tabOptions = computed<Array<{ label: string; value: InspectorTab }>>(() => [
  { label: t("inspector.tabs.containers"), value: "containers" },
  { label: t("inspector.tabs.objects"), value: "objects" },
]);

function parsePositiveInt(raw: unknown): number | null {
  if (typeof raw !== "string" || !/^\d+$/.test(raw)) {
    return null;
  }
  const value = Number(raw);
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

function resolveRouteTab(): InspectorTab {
  if (route.query.tab === "objects" || route.query.tab === "containers") {
    return route.query.tab;
  }
  if (
    parsePositiveInt(route.query.object) !== null ||
    parsePositiveInt(route.query.container) !== null ||
    (typeof route.query.class === "string" && route.query.class.trim().length > 0)
  ) {
    return "objects";
  }
  return "containers";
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

function syncRouteQuery(): void {
  const nextQuery: Record<string, string> = {};
  if (selectedSnapshotId.value) {
    nextQuery.snapshot = selectedSnapshotId.value;
  }
  nextQuery.tab = activeTab.value;
  if (activeTab.value === "objects") {
    if (activeContainerId.value !== null) {
      nextQuery.container = String(activeContainerId.value);
    }
    if (activeClassName.value) {
      nextQuery.class = activeClassName.value;
    }
    if (activeObjectId.value !== null) {
      nextQuery.object = String(activeObjectId.value);
    }
  }

  const same =
    (typeof route.query.snapshot === "string" ? route.query.snapshot : undefined) === nextQuery.snapshot &&
    (typeof route.query.tab === "string" ? route.query.tab : undefined) === nextQuery.tab &&
    (typeof route.query.container === "string" ? route.query.container : undefined) === nextQuery.container &&
    (typeof route.query.class === "string" ? route.query.class : undefined) === nextQuery.class &&
    (typeof route.query.object === "string" ? route.query.object : undefined) === nextQuery.object;

  if (same) {
    return;
  }
  void router.replace({
    name: "workspace-inspector",
    params: { workspaceId: props.workspaceId },
    query: nextQuery,
  });
}

function applyRouteState(): void {
  activeTab.value = resolveRouteTab();
  if (activeTab.value !== "objects") {
    return;
  }
  const nextContainer = parsePositiveInt(route.query.container);
  if (nextContainer !== activeContainerId.value) {
    activeContainerId.value = nextContainer;
    activeContainerLabel.value = null;
  }
  activeClassName.value = typeof route.query.class === "string" ? route.query.class.trim() : "";
  activeObjectId.value = parsePositiveInt(route.query.object);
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

function handleSnapshotChange(nextId: string): void {
  if (nextId === selectedSnapshotId.value) {
    return;
  }
  selectedSnapshotId.value = nextId;
  activeContainerId.value = null;
  activeContainerLabel.value = null;
  activeClassName.value = "";
  activeObjectId.value = null;
  inspectorStore.resetAll();
  syncRouteQuery();
}

function handleTabChange(nextTab: string | number | boolean): void {
  if (nextTab !== "containers" && nextTab !== "objects") {
    return;
  }
  activeTab.value = nextTab;
  syncRouteQuery();
}

function handleInspectContainerObjects(container: ContainerRecord, className?: string): void {
  activeContainerId.value = container.id;
  activeContainerLabel.value = container.vpath ?? null;
  activeClassName.value = className ?? "";
  activeObjectId.value = null;
  activeTab.value = "objects";
  syncRouteQuery();
}

function handleUpdateContainerId(nextId: number | null): void {
  activeContainerId.value = nextId;
  if (nextId === null) {
    activeContainerLabel.value = null;
  }
  syncRouteQuery();
}

function handleUpdateClassName(nextClass: string): void {
  activeClassName.value = nextClass;
  syncRouteQuery();
}

function handleUpdateObjectId(nextId: number | null): void {
  activeObjectId.value = nextId;
  syncRouteQuery();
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

function goToWorkspaces(): void {
  void router.push({ name: "workspaces" });
}

watch(
  () => props.workspaceId,
  (id) => {
    selectedSnapshotId.value = null;
    activeContainerId.value = null;
    activeContainerLabel.value = null;
    activeClassName.value = "";
    activeObjectId.value = null;
    inspectorStore.resetAll();
    applyRouteState();
    void loadWorkspace(id);
  },
  { immediate: true },
);

watch(
  () => [workspace.value?.id, currentSnapshots.value] as const,
  ([wsId, snapshots]) => {
    if (!wsId) {
      return;
    }
    const nextSnapshotId = resolveDefaultSnapshotId(snapshots);
    if (nextSnapshotId !== selectedSnapshotId.value) {
      selectedSnapshotId.value = nextSnapshotId;
      syncRouteQuery();
    }
  },
  { immediate: true },
);

watch(
  () => [route.query.snapshot, route.query.tab, route.query.container, route.query.class, route.query.object] as const,
  ([querySnapshot]) => {
    if (
      typeof querySnapshot === "string" &&
      querySnapshot !== selectedSnapshotId.value &&
      currentSnapshots.value.some((item) => item.id === querySnapshot)
    ) {
      selectedSnapshotId.value = querySnapshot;
    }
    applyRouteState();
  },
);

onUnmounted(() => {
  inspectorStore.resetAll();
});
</script>

<template>
  <div v-loading="loadingWorkspace && !workspace" class="flex h-full min-h-0 flex-col gap-3">
    <div class="flex shrink-0 flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-center gap-3">
        <h1 class="m-0 text-xl font-semibold text-[var(--el-text-color-primary)]">
          {{ t("nav.inspector") }}
        </h1>
        <el-segmented
          v-if="workspace && selectedSnapshot && isSnapshotIndexed"
          :model-value="activeTab"
          :options="tabOptions"
          @change="handleTabChange"
        />
      </div>

      <div v-if="workspace && currentSnapshots.length > 0" class="flex flex-wrap items-center gap-2">
        <el-select
          :model-value="selectedSnapshotId ?? undefined"
          class="w-[260px]! sm:w-[320px]!"
          :placeholder="t('inspector.snapshotPlaceholder')"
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
    </div>

    <el-result
      v-if="!loadingWorkspace && detailState === 'not_found'"
      icon="warning"
      :title="t('overview.notFoundTitle')"
      :sub-title="t('overview.notFoundDescription')"
    >
      <template #extra>
        <el-button type="primary" @click="goToWorkspaces">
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
        <KeepAlive :max="2">
          <ContainersTableSection
            v-if="activeTab === 'containers'"
            :key="`${workspaceId}:containers`"
            :workspace-id="workspaceId"
            :snapshot-id="selectedSnapshot.id"
            :indexed-version="selectedSnapshot.indexed_at"
            @inspect-objects="handleInspectContainerObjects"
          />

          <ObjectsBrowserSection
            v-else
            :key="`${workspaceId}:objects`"
            :workspace-id="workspaceId"
            :snapshot-id="selectedSnapshot.id"
            :indexed-version="selectedSnapshot.indexed_at"
            :container-id="activeContainerId"
            :container-label="activeContainerLabel"
            :class-name="activeClassName"
            :object-id="activeObjectId"
            @update:container-id="handleUpdateContainerId"
            @update:container-label="(val) => (activeContainerLabel = val)"
            @update:class-name="handleUpdateClassName"
            @update:object-id="handleUpdateObjectId"
          />
        </KeepAlive>
      </template>
    </template>
  </div>
</template>
