<script setup lang="ts">
import { ArrowLeft, Close, CopyDocument, Refresh } from "@element-plus/icons-vue";
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import type { ObjectDependenciesResult, ObjectDependencyEdge } from "@/api/client";
import ObjectDependencyGraph from "@/components/ObjectDependencyGraph.vue";
import { copyTextWithToast } from "@/utils/clipboard";
import { formatBytes } from "@/utils/format";

const props = defineProps<{
  dependencies: ObjectDependenciesResult | null;
  loading: boolean;
  errorMessage: string;
  canGoBack: boolean;
  closable?: boolean;
}>();

const emit = defineEmits<{
  retry: [];
  goBack: [];
  selectObject: [objectId: number];
  filterClass: [className: string];
  filterContainer: [containerId: number, vpath: string | null];
  close: [];
}>();

const { t } = useI18n();
const activeEdgeTab = ref<"outgoing" | "incoming">("outgoing");

const activeResult = computed<ObjectDependenciesResult | null>(() =>
  props.loading || props.errorMessage ? null : props.dependencies,
);
const activeObject = computed(() => activeResult.value?.object ?? null);
const outgoingEdges = computed<ObjectDependencyEdge[]>(() => activeResult.value?.outgoing ?? []);
const incomingEdges = computed<ObjectDependencyEdge[]>(() => activeResult.value?.incoming ?? []);

const objectDisplayTitle = computed(() => {
  const obj = activeObject.value;
  if (!obj) {
    return "";
  }
  const trimmed = obj.name.trim();
  return trimmed.length > 0 ? trimmed : t("inspector.objects.unnamedObject", { pathId: obj.path_id });
});

const formattedMetadata = computed(() => {
  const metadata = activeObject.value?.metadata;
  if (!metadata || Object.keys(metadata).length === 0) {
    return "";
  }
  return JSON.stringify(metadata, null, 2);
});

function copyText(value: string): void {
  void copyTextWithToast(value, t("inspector.copiedToast"), t("inspector.copyFailedToast"));
}

watch(
  () => activeObject.value?.id,
  () => {
    if (outgoingEdges.value.length === 0 && incomingEdges.value.length > 0) {
      activeEdgeTab.value = "incoming";
    } else {
      activeEdgeTab.value = "outgoing";
    }
  },
);
</script>

<template>
  <div class="flex h-full min-h-0 flex-col bg-[var(--el-bg-color)]">
    <div
      class="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--el-border-color-light)] px-4 py-3"
    >
      <div class="flex min-w-0 flex-1 items-center gap-2">
        <el-button
          v-if="canGoBack"
          size="small"
          :icon="ArrowLeft"
          :title="t('inspector.detail.backButton')"
          @click="emit('goBack')"
        >
          {{ t("inspector.detail.backButton") }}
        </el-button>
        <div class="min-w-0 flex-1">
          <div class="truncate text-sm font-semibold text-[var(--el-text-color-primary)]" :title="objectDisplayTitle">
            {{ activeObject ? objectDisplayTitle : t("inspector.detail.emptyTitle") }}
          </div>
          <div v-if="activeObject" class="mt-0.5 flex items-center gap-1.5">
            <el-tag
              size="small"
              effect="plain"
              class="cursor-pointer"
              :title="t('inspector.objects.clickToFilterClass')"
              @click="emit('filterClass', activeObject.class_name)"
            >
              {{ activeObject.class_name }}
            </el-tag>
            <span class="truncate font-mono text-xs text-[var(--el-text-color-secondary)]">
              #{{ activeObject.path_id }}
            </span>
          </div>
        </div>
      </div>

      <el-button v-if="closable" text circle size="small" :icon="Close" @click="emit('close')" />
    </div>

    <div v-loading="loading" class="min-h-0 flex-1 overflow-y-auto p-4">
      <div
        v-if="!loading && errorMessage"
        class="flex h-full min-h-[220px] flex-col items-center justify-center gap-3 text-center"
      >
        <el-result icon="error" :title="t('inspector.detail.loadErrorTitle')" :sub-title="errorMessage">
          <template #extra>
            <el-button type="primary" size="small" :icon="Refresh" @click="emit('retry')">
              {{ t("common.retry") }}
            </el-button>
          </template>
        </el-result>
      </div>

      <div v-else-if="!loading && !activeObject" class="flex h-full min-h-[240px] items-center justify-center">
        <el-empty :image-size="72" :description="t('inspector.detail.emptyDescription')" />
      </div>

      <div v-else-if="activeObject" class="flex flex-col gap-5">
        <div class="flex flex-col gap-2">
          <span class="text-sm font-medium text-[var(--el-text-color-primary)]">
            {{ t("inspector.detail.infoSection") }}
          </span>
          <el-descriptions :column="1" size="small" border>
            <el-descriptions-item :label="t('inspector.detail.fields.objectId')">
              <code class="text-xs">#{{ activeObject.id }}</code>
            </el-descriptions-item>
            <el-descriptions-item :label="t('inspector.detail.fields.containerId')">
              <el-button
                link
                type="primary"
                size="small"
                @click="emit('filterContainer', activeObject.container_id, activeObject.source_vpath ?? null)"
              >
                #{{ activeObject.container_id }}
              </el-button>
            </el-descriptions-item>
            <el-descriptions-item :label="t('inspector.detail.fields.cabName')">
              <code class="break-all text-xs">{{ activeObject.cab_name }}</code>
            </el-descriptions-item>
            <el-descriptions-item :label="t('inspector.detail.fields.pathId')">
              <code class="text-xs">{{ activeObject.path_id }}</code>
            </el-descriptions-item>
            <el-descriptions-item :label="t('inspector.detail.fields.byteSize')">
              {{ formatBytes(activeObject.byte_size ?? 0) }}
            </el-descriptions-item>
            <el-descriptions-item
              v-if="activeObject.container_path"
              :label="t('inspector.detail.fields.containerPath')"
            >
              <code class="break-all text-xs">{{ activeObject.container_path }}</code>
            </el-descriptions-item>
            <el-descriptions-item v-if="activeObject.source_vpath" :label="t('inspector.detail.fields.sourceVpath')">
              <div class="flex items-start justify-between gap-2">
                <code class="break-all text-xs">{{ activeObject.source_vpath }}</code>
                <el-button
                  link
                  size="small"
                  :icon="CopyDocument"
                  :title="t('inspector.copyPath')"
                  @click="copyText(activeObject.source_vpath ?? '')"
                />
              </div>
            </el-descriptions-item>
          </el-descriptions>
        </div>

        <div v-if="formattedMetadata" class="flex flex-col gap-2">
          <span class="text-sm font-medium text-[var(--el-text-color-primary)]">
            {{ t("inspector.detail.metadataSection") }}
          </span>
          <pre
            class="m-0 max-h-[180px] overflow-auto rounded border border-[var(--el-border-color-lighter)] bg-[var(--el-fill-color-lighter)] p-3 font-mono text-xs leading-relaxed text-[var(--el-text-color-primary)]"
            v-text="formattedMetadata"
          />
        </div>

        <div class="flex flex-col gap-3">
          <span class="text-sm font-medium text-[var(--el-text-color-primary)]">
            {{ t("inspector.dependencies.sectionTitle") }}
          </span>

          <ObjectDependencyGraph
            v-if="activeResult"
            :dependencies="activeResult"
            @select-object="emit('selectObject', $event)"
          />

          <el-tabs v-model="activeEdgeTab" class="dependency-tabs">
            <el-tab-pane
              name="outgoing"
              :label="t('inspector.dependencies.outgoingTab', { count: outgoingEdges.length })"
            >
              <div
                v-if="outgoingEdges.length === 0"
                class="py-4 text-center text-xs text-[var(--el-text-color-secondary)]"
              >
                {{ t("inspector.dependencies.noOutgoing") }}
              </div>
              <el-table v-else :data="outgoingEdges" size="small" border>
                <el-table-column :label="t('inspector.dependencies.columns.target')" min-width="150">
                  <template #default="{ row }">
                    <div class="flex flex-col gap-0.5">
                      <el-button
                        v-if="row.resolved_target_object_id !== null && row.resolved_target_object_id !== undefined"
                        link
                        type="primary"
                        size="small"
                        class="justify-start! p-0! text-left!"
                        @click="emit('selectObject', row.resolved_target_object_id)"
                      >
                        <span class="truncate">
                          {{ row.target_name?.trim() || `#${row.target_path_id}` }}
                        </span>
                      </el-button>
                      <span v-else class="font-mono text-xs text-[var(--el-text-color-secondary)]">
                        {{ row.target_cab_name }} #{{ row.target_path_id }}
                      </span>
                      <span v-if="row.target_vpath" class="truncate text-[11px] text-[var(--el-text-color-secondary)]">
                        {{ row.target_vpath }}
                      </span>
                    </div>
                  </template>
                </el-table-column>
                <el-table-column :label="t('inspector.dependencies.columns.className')" width="110">
                  <template #default="{ row }">
                    <el-tag v-if="row.target_class_name" size="small" effect="plain">
                      {{ row.target_class_name }}
                    </el-tag>
                    <el-tag v-else size="small" type="info" effect="plain">
                      {{ t("inspector.dependencies.unresolvedBadge") }}
                    </el-tag>
                  </template>
                </el-table-column>
              </el-table>
            </el-tab-pane>

            <el-tab-pane
              name="incoming"
              :label="t('inspector.dependencies.incomingTab', { count: incomingEdges.length })"
            >
              <div
                v-if="incomingEdges.length === 0"
                class="py-4 text-center text-xs text-[var(--el-text-color-secondary)]"
              >
                {{ t("inspector.dependencies.noIncoming") }}
              </div>
              <el-table v-else :data="incomingEdges" size="small" border>
                <el-table-column :label="t('inspector.dependencies.columns.source')" min-width="150">
                  <template #default="{ row }">
                    <div class="flex flex-col gap-0.5">
                      <el-button
                        link
                        type="primary"
                        size="small"
                        class="justify-start! p-0! text-left!"
                        @click="emit('selectObject', row.source_object_id)"
                      >
                        <span class="truncate">
                          {{ row.source_name?.trim() || `#${row.source_object_id}` }}
                        </span>
                      </el-button>
                      <span v-if="row.source_vpath" class="truncate text-[11px] text-[var(--el-text-color-secondary)]">
                        {{ row.source_vpath }}
                      </span>
                    </div>
                  </template>
                </el-table-column>
                <el-table-column :label="t('inspector.dependencies.columns.className')" width="110">
                  <template #default="{ row }">
                    <el-tag v-if="row.source_class_name" size="small" effect="plain">
                      {{ row.source_class_name }}
                    </el-tag>
                  </template>
                </el-table-column>
              </el-table>
            </el-tab-pane>
          </el-tabs>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.dependency-tabs :deep(.el-tabs__header) {
  margin-bottom: 10px;
}
</style>
