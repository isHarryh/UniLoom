<script setup lang="ts">
import { Close, CopyDocument } from "@element-plus/icons-vue";
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { ContainerRecord, ObjectClassSummary } from "@/api/client";
import { copyTextWithToast } from "@/utils/clipboard";
import { formatDateTime } from "@/utils/format";

const props = defineProps<{
  container: ContainerRecord | null;
  classBreakdown: ObjectClassSummary[];
  loadingClasses: boolean;
  closable?: boolean;
}>();

const emit = defineEmits<{
  inspectObjects: [container: ContainerRecord, className?: string];
  close: [];
}>();

const { t, locale } = useI18n();

const containerTitle = computed(() => {
  const item = props.container;
  if (!item) {
    return "";
  }
  if (!item.vpath) {
    return `#${item.id}`;
  }
  const segments = item.vpath.split("/").filter(Boolean);
  return segments[segments.length - 1] ?? item.vpath;
});

const formattedMetadata = computed(() => {
  const metadata = props.container?.metadata;
  if (!metadata || Object.keys(metadata).length === 0) {
    return "";
  }
  return JSON.stringify(metadata, null, 2);
});

function copyText(value: string): void {
  void copyTextWithToast(value, t("inspector.copiedToast"), t("inspector.copyFailedToast"));
}
</script>

<template>
  <div class="flex h-full min-h-0 flex-col bg-[var(--el-bg-color)]">
    <div
      class="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--el-border-color-light)] px-4 py-3"
    >
      <div class="min-w-0 flex-1">
        <div
          class="truncate text-sm font-semibold text-[var(--el-text-color-primary)]"
          :title="container?.vpath ?? containerTitle"
        >
          {{ container ? containerTitle : t("inspector.containers.detail.emptyTitle") }}
        </div>
        <div v-if="container" class="mt-0.5 flex items-center gap-1.5">
          <el-tag size="small" effect="plain" :type="container.container_type === 'unity_ab' ? 'primary' : 'info'">
            {{ t(`inspector.containers.type.${container.container_type}`) }}
          </el-tag>
          <el-tag size="small" effect="light" :type="container.status === 'ok' ? 'success' : 'danger'">
            {{ t(`inspector.containers.status.${container.status}`) }}
          </el-tag>
        </div>
      </div>

      <div class="flex shrink-0 items-center gap-1.5">
        <el-button
          v-if="container"
          type="primary"
          size="small"
          :disabled="(container.object_count ?? 0) === 0"
          @click="emit('inspectObjects', container)"
        >
          {{ t("inspector.containers.detail.viewAllObjects") }}
        </el-button>
        <el-button v-if="closable" text circle size="small" :icon="Close" @click="emit('close')" />
      </div>
    </div>

    <div class="min-h-0 flex-1 overflow-y-auto p-4">
      <div v-if="!container" class="flex h-full min-h-[240px] items-center justify-center">
        <el-empty :image-size="72" :description="t('inspector.containers.detail.emptyDescription')" />
      </div>

      <div v-else class="flex flex-col gap-5">
        <el-alert
          v-if="container.error_message"
          type="error"
          :title="t('inspector.containers.errorTitle')"
          :description="container.error_message"
          :closable="false"
          show-icon
        />

        <div class="flex flex-col gap-2">
          <span class="text-sm font-medium text-[var(--el-text-color-primary)]">
            {{ t("inspector.containers.detail.infoSection") }}
          </span>
          <el-descriptions :column="1" size="small" border>
            <el-descriptions-item :label="t('inspector.containers.fields.containerId')">
              <code class="text-xs">#{{ container.id }}</code>
            </el-descriptions-item>
            <el-descriptions-item v-if="container.vpath" :label="t('inspector.containers.fields.vpath')">
              <div class="flex items-start justify-between gap-2">
                <code class="break-all text-xs">{{ container.vpath }}</code>
                <el-button
                  link
                  size="small"
                  :icon="CopyDocument"
                  :title="t('inspector.copyPath')"
                  @click="copyText(container.vpath ?? '')"
                />
              </div>
            </el-descriptions-item>
            <el-descriptions-item :label="t('inspector.containers.fields.objects')">
              <span class="font-mono text-xs">{{ container.object_count ?? 0 }}</span>
            </el-descriptions-item>
            <el-descriptions-item :label="t('inspector.containers.fields.indexedAt')">
              {{ formatDateTime(container.indexed_at, locale) }}
            </el-descriptions-item>
            <el-descriptions-item :label="t('inspector.containers.fields.sha256')">
              <div class="flex items-start justify-between gap-2">
                <code class="break-all text-xs">{{ container.content_sha256 }}</code>
                <el-button
                  link
                  size="small"
                  :icon="CopyDocument"
                  :title="t('inspector.copySha256')"
                  @click="copyText(container.content_sha256)"
                />
              </div>
            </el-descriptions-item>
          </el-descriptions>
        </div>

        <div v-if="(container.object_count ?? 0) > 0" class="flex flex-col gap-2">
          <div class="flex items-center justify-between gap-2">
            <span class="text-sm font-medium text-[var(--el-text-color-primary)]">
              {{ t("inspector.containers.detail.classBreakdownSection") }}
            </span>
            <span class="text-xs text-[var(--el-text-color-secondary)]">
              {{ t("inspector.containers.detail.clickClassToInspect") }}
            </span>
          </div>

          <div
            v-loading="loadingClasses"
            class="min-h-[48px] rounded border border-[var(--el-border-color-lighter)] bg-[var(--el-fill-color-lighter)] p-3"
          >
            <div v-if="classBreakdown.length > 0" class="flex flex-wrap gap-2">
              <el-tag
                v-for="item in classBreakdown"
                :key="item.class_name"
                size="small"
                effect="plain"
                class="cursor-pointer transition-opacity hover:opacity-80"
                @click="emit('inspectObjects', container, item.class_name)"
              >
                {{ item.class_name }} ({{ item.count }})
              </el-tag>
            </div>
            <div v-else-if="!loadingClasses" class="text-center text-xs text-[var(--el-text-color-secondary)]">
              {{ t("inspector.containers.detail.classBreakdownEmpty") }}
            </div>
          </div>
        </div>

        <div v-if="formattedMetadata" class="flex flex-col gap-2">
          <span class="text-sm font-medium text-[var(--el-text-color-primary)]">
            {{ t("inspector.containers.fields.metadata") }}
          </span>
          <pre
            class="m-0 max-h-[220px] overflow-auto rounded border border-[var(--el-border-color-lighter)] bg-[var(--el-fill-color-lighter)] p-3 font-mono text-xs leading-relaxed text-[var(--el-text-color-primary)]"
            v-text="formattedMetadata"
          />
        </div>
      </div>
    </div>
  </div>
</template>
