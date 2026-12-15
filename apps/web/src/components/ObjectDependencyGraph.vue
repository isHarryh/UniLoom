<script setup lang="ts">
import { ArrowDown, ArrowRight } from "@element-plus/icons-vue";
import {
  Background,
  Controls,
  type Edge,
  Handle,
  MarkerType,
  type Node,
  type NodeMouseEvent,
  Position,
  VueFlow,
} from "@xyflow/vue";
import { storeToRefs } from "pinia";
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import type { ObjectDependenciesResult, ObjectDependencyEdge } from "@/api/client";
import { usePreferencesStore } from "@/stores/preferences";

type DepNodeRole = "incoming" | "center" | "outgoing" | "unresolved";

interface DepNodeData extends Record<string, unknown> {
  role: DepNodeRole;
  title: string;
  subtitle: string;
  className: string;
  objectId: number | null;
  tooltip: string;
}

type DepFlowNode = Node<DepNodeData>;

const DEFAULT_SIDE_LIMIT = 15;
const EXPANDED_SIDE_LIMIT = 40;
const NODE_HEIGHT = 64;
const ROW_GAP = 16;
const COL_GAP = 250;

const props = defineProps<{
  dependencies: ObjectDependenciesResult;
}>();

const emit = defineEmits<{
  selectObject: [objectId: number];
}>();

const { t } = useI18n();
const preferences = usePreferencesStore();
const { isDark } = storeToRefs(preferences);

const collapsed = ref(false);
const showMoreNodes = ref(false);

interface DedupedSideItem {
  key: string;
  objectId: number | null;
  title: string;
  className: string;
  subtitle: string;
  tooltip: string;
  count: number;
}

function formatObjectTitle(name: string | null | undefined, fallbackId: number): string {
  const trimmed = name?.trim() ?? "";
  return trimmed.length > 0 ? trimmed : `#${fallbackId}`;
}

function dedupeIncoming(edges: ObjectDependencyEdge[]): DedupedSideItem[] {
  const map = new Map<string, DedupedSideItem>();
  for (const edge of edges) {
    const key = `obj:${edge.source_object_id}`;
    const existing = map.get(key);
    if (existing) {
      existing.count += 1;
      continue;
    }
    const title = formatObjectTitle(edge.source_name, edge.source_object_id);
    const className = edge.source_class_name ?? "Object";
    const subtitle = edge.source_vpath ?? `#${edge.source_object_id}`;
    map.set(key, {
      key,
      objectId: edge.source_object_id,
      title,
      className,
      subtitle,
      tooltip: `${className} · ${title}\n${subtitle}`,
      count: 1,
    });
  }
  return Array.from(map.values());
}

function dedupeOutgoing(edges: ObjectDependencyEdge[]): DedupedSideItem[] {
  const map = new Map<string, DedupedSideItem>();
  for (const edge of edges) {
    const resolvedId = edge.resolved_target_object_id ?? null;
    const key = resolvedId !== null ? `obj:${resolvedId}` : `raw:${edge.target_cab_name}:${edge.target_path_id}`;
    const existing = map.get(key);
    if (existing) {
      existing.count += 1;
      continue;
    }
    if (resolvedId !== null) {
      const title = formatObjectTitle(edge.target_name, resolvedId);
      const className = edge.target_class_name ?? "Object";
      const subtitle = edge.target_vpath ?? `#${resolvedId}`;
      map.set(key, {
        key,
        objectId: resolvedId,
        title,
        className,
        subtitle,
        tooltip: `${className} · ${title}\n${subtitle}`,
        count: 1,
      });
    } else {
      const title = `#${edge.target_path_id}`;
      const subtitle = edge.target_cab_name;
      map.set(key, {
        key,
        objectId: null,
        title,
        className: t("inspector.dependencies.unresolvedBadge"),
        subtitle,
        tooltip: `${edge.target_cab_name} · PathID ${edge.target_path_id}`,
        count: 1,
      });
    }
  }
  return Array.from(map.values());
}

const allIncoming = computed(() => dedupeIncoming(props.dependencies.incoming ?? []));
const allOutgoing = computed(() => dedupeOutgoing(props.dependencies.outgoing ?? []));

const totalUniqueNeighbors = computed(() => allIncoming.value.length + allOutgoing.value.length);

const sideLimit = computed(() => (showMoreNodes.value ? EXPANDED_SIDE_LIMIT : DEFAULT_SIDE_LIMIT));
const visibleIncoming = computed(() => allIncoming.value.slice(0, sideLimit.value));
const visibleOutgoing = computed(() => allOutgoing.value.slice(0, sideLimit.value));

const hiddenCount = computed(
  () =>
    Math.max(0, allIncoming.value.length - visibleIncoming.value.length) +
    Math.max(0, allOutgoing.value.length - visibleOutgoing.value.length),
);

const canToggleExpand = computed(
  () => allIncoming.value.length > DEFAULT_SIDE_LIMIT || allOutgoing.value.length > DEFAULT_SIDE_LIMIT,
);

const graphData = computed<{ nodes: DepFlowNode[]; edges: Edge[] }>(() => {
  const focal = props.dependencies.object;
  const inc = visibleIncoming.value;
  const out = visibleOutgoing.value;

  const stepY = NODE_HEIGHT + ROW_GAP;
  const maxRows = Math.max(1, inc.length, out.length);
  const totalHeight = maxRows * stepY - ROW_GAP;

  const nodes: DepFlowNode[] = [];
  const edges: Edge[] = [];

  const hasIncoming = inc.length > 0;
  const centerX = hasIncoming ? COL_GAP : 0;
  const centerY = Math.round((totalHeight - NODE_HEIGHT) / 2);

  const focalTitle = formatObjectTitle(focal.name, focal.path_id);
  nodes.push({
    id: "center",
    type: "depNode",
    position: { x: centerX, y: centerY },
    data: {
      role: "center",
      title: focalTitle,
      className: focal.class_name,
      subtitle: focal.source_vpath ?? `${focal.cab_name} #${focal.path_id}`,
      objectId: focal.id,
      tooltip: `${focal.class_name} · ${focalTitle}\n${focal.source_vpath ?? focal.cab_name}`,
    },
    draggable: false,
    selectable: false,
  });

  if (hasIncoming) {
    const incHeight = inc.length * stepY - ROW_GAP;
    const startY = Math.round((totalHeight - incHeight) / 2);
    inc.forEach((item, index) => {
      const nodeId = `in-${index}`;
      nodes.push({
        id: nodeId,
        type: "depNode",
        position: { x: 0, y: startY + index * stepY },
        data: {
          role: "incoming",
          title: item.title,
          className: item.className,
          subtitle: item.subtitle,
          objectId: item.objectId,
          tooltip: item.tooltip,
        },
        draggable: false,
      });
      edges.push({
        id: `e-${nodeId}-center`,
        source: nodeId,
        target: "center",
        label: item.count > 1 ? `×${item.count}` : undefined,
        markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 },
        style: { stroke: "var(--el-color-info)", strokeWidth: 1.5 },
      });
    });
  }

  if (out.length > 0) {
    const outX = centerX + COL_GAP;
    const outHeight = out.length * stepY - ROW_GAP;
    const startY = Math.round((totalHeight - outHeight) / 2);
    out.forEach((item, index) => {
      const nodeId = `out-${index}`;
      const isResolved = item.objectId !== null;
      nodes.push({
        id: nodeId,
        type: "depNode",
        position: { x: outX, y: startY + index * stepY },
        data: {
          role: isResolved ? "outgoing" : "unresolved",
          title: item.title,
          className: item.className,
          subtitle: item.subtitle,
          objectId: item.objectId,
          tooltip: item.tooltip,
        },
        draggable: false,
      });
      edges.push({
        id: `e-center-${nodeId}`,
        source: "center",
        target: nodeId,
        label: item.count > 1 ? `×${item.count}` : undefined,
        markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 },
        style: isResolved
          ? { stroke: "var(--el-color-primary)", strokeWidth: 1.6 }
          : { stroke: "var(--el-text-color-placeholder)", strokeWidth: 1.4, strokeDasharray: "4 3" },
      });
    });
  }

  return { nodes, edges };
});

const graphRenderKey = computed(
  () => `${props.dependencies.object.id}:${visibleIncoming.value.length}:${visibleOutgoing.value.length}`,
);

function handleNodeClick({ node }: NodeMouseEvent<DepFlowNode>): void {
  const targetId = node.data?.objectId;
  if (typeof targetId === "number" && targetId !== props.dependencies.object.id) {
    emit("selectObject", targetId);
  }
}

watch(
  () => props.dependencies.object.id,
  () => {
    showMoreNodes.value = false;
  },
);
</script>

<template>
  <div
    class="overflow-hidden rounded-md border border-[var(--el-border-color-lighter)] bg-[var(--el-fill-color-blank)]"
  >
    <div
      class="flex items-center justify-between gap-2 border-b border-[var(--el-border-color-lighter)] bg-[var(--el-fill-color-lighter)] px-3 py-1.5"
    >
      <button
        type="button"
        class="inline-flex cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-xs font-medium text-[var(--el-text-color-primary)]"
        @click="collapsed = !collapsed"
      >
        <el-icon :size="12">
          <ArrowRight v-if="collapsed" />
          <ArrowDown v-else />
        </el-icon>
        <span>{{ t("inspector.dependencies.graphTitle") }}</span>
        <span class="font-normal text-[var(--el-text-color-secondary)]">
          ({{ allIncoming.length }} → 1 → {{ allOutgoing.length }})
        </span>
      </button>

      <div class="flex items-center gap-2">
        <span v-if="!collapsed && hiddenCount > 0" class="text-[11px] text-[var(--el-text-color-secondary)]">
          {{ t("inspector.dependencies.graphTruncated", { count: hiddenCount }) }}
        </span>
        <el-button
          v-if="!collapsed && canToggleExpand"
          link
          size="small"
          type="primary"
          @click="showMoreNodes = !showMoreNodes"
        >
          {{ showMoreNodes ? t("inspector.dependencies.graphShowLess") : t("inspector.dependencies.graphShowMore") }}
        </el-button>
      </div>
    </div>

    <div v-if="!collapsed">
      <div
        v-if="totalUniqueNeighbors === 0"
        class="px-3 py-6 text-center text-xs text-[var(--el-text-color-secondary)]"
      >
        {{ t("inspector.dependencies.graphEmpty") }}
      </div>

      <div v-else class="uniloom-dep-flow h-[260px] w-full">
        <VueFlow
          :key="graphRenderKey"
          :nodes="graphData.nodes"
          :edges="graphData.edges"
          :force-color-mode="isDark ? 'dark' : 'light'"
          :nodes-draggable="false"
          :nodes-connectable="false"
          :elements-selectable="false"
          :min-zoom="0.25"
          :max-zoom="1.75"
          :default-marker-color="null"
          :pro-options="{ hideAttribution: true }"
          fit-view
          :fit-view-options="{ padding: 0.18, maxZoom: 1.05 }"
          @node-click="handleNodeClick"
        >
          <Background variant="dots" :gap="16" :size="1" color="var(--el-border-color)" />
          <Controls :show-interactive="false" position="bottom-left" />

          <template #node-depNode="{ data }">
            <div
              class="dep-node-card"
              :class="[
                `dep-node-card--${data.role}`,
                data.objectId !== null && data.role !== 'center' ? 'cursor-pointer' : 'cursor-default',
              ]"
              :title="data.tooltip"
            >
              <Handle v-if="data.role !== 'incoming'" type="target" :position="Position.Left" class="dep-node-handle" />
              <div class="flex items-center justify-between gap-1.5">
                <span class="dep-node-class truncate">{{ data.className }}</span>
                <span v-if="data.role === 'center'" class="dep-node-focal-dot" />
              </div>
              <div class="dep-node-title truncate">{{ data.title }}</div>
              <div class="dep-node-sub truncate">{{ data.subtitle }}</div>
              <Handle
                v-if="data.role !== 'outgoing' && data.role !== 'unresolved'"
                type="source"
                :position="Position.Right"
                class="dep-node-handle"
              />
            </div>
          </template>
        </VueFlow>
      </div>
    </div>
  </div>
</template>

<style scoped>
.uniloom-dep-flow :deep(.vue-flow) {
  --xy-background-color: var(--el-bg-color-page);
  --xy-edge-stroke: var(--el-border-color-darker);
  --xy-controls-button-background-color: var(--el-bg-color);
  --xy-controls-button-background-color-hover: var(--el-fill-color-light);
  --xy-controls-button-color: var(--el-text-color-regular);
  --xy-controls-button-border-color: var(--el-border-color-light);
}

.uniloom-dep-flow :deep(.vue-flow__edge-text) {
  font-size: 10px;
  fill: var(--el-text-color-secondary);
}

.uniloom-dep-flow :deep(.vue-flow__edge-textbg) {
  fill: var(--el-bg-color);
}

.dep-node-card {
  width: 184px;
  padding: 6px 9px;
  border-radius: 6px;
  border: 1px solid var(--el-border-color);
  background-color: var(--el-bg-color);
  color: var(--el-text-color-primary);
  box-shadow: 0 1px 2px rgb(0 0 0 / 0.06);
  transition:
    border-color 0.15s ease,
    box-shadow 0.15s ease;
}

.dep-node-card--center {
  border-color: var(--el-color-primary);
  border-width: 1.5px;
  background-color: var(--el-color-primary-light-9);
}

.dep-node-card--incoming:hover,
.dep-node-card--outgoing:hover {
  border-color: var(--el-color-primary);
  box-shadow: 0 2px 6px rgb(0 0 0 / 0.1);
}

.dep-node-card--unresolved {
  border-style: dashed;
  border-color: var(--el-border-color-darker);
  background-color: var(--el-fill-color-lighter);
  color: var(--el-text-color-secondary);
}

.dep-node-class {
  font-size: 10px;
  font-weight: 600;
  color: var(--el-color-primary);
}

.dep-node-card--unresolved .dep-node-class {
  color: var(--el-text-color-secondary);
}

.dep-node-focal-dot {
  width: 6px;
  height: 6px;
  border-radius: 9999px;
  background-color: var(--el-color-primary);
  flex-shrink: 0;
}

.dep-node-title {
  margin-top: 2px;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.3;
}

.dep-node-sub {
  margin-top: 2px;
  font-size: 10px;
  color: var(--el-text-color-secondary);
  line-height: 1.25;
}

.dep-node-handle {
  width: 6px;
  height: 6px;
  opacity: 0;
  pointer-events: none;
}
</style>
