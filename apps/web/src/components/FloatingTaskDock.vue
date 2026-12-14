<script setup lang="ts">
import { List, Loading, WarningFilled } from "@element-plus/icons-vue";
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import type { JobStatus } from "@/api/client";
import { isActiveJobStatus, isTerminalJobStatus } from "@/stores/realtime";

export interface FloatingTaskItem {
  id: string;
  title: string;
  status: JobStatus;
  message: string;
  progressPercent: number | null;
  progressMeta: string;
  stats: string[];
  warnings: string[];
  error: string | null;
  timeLabel: string;
}

const MAX_INLINE_WARNINGS = 3;

const props = withDefaults(
  defineProps<{
    tasks: FloatingTaskItem[];
    hasAttention?: boolean;
    cleaning?: boolean;
    title?: string;
  }>(),
  {
    hasAttention: false,
    cleaning: false,
    title: undefined,
  },
);

const emit = defineEmits<{
  cleanup: [];
  open: [];
}>();

const { t } = useI18n();
const visible = ref(false);

const dockTitle = computed(() => props.title ?? t("tasks.title"));
const activeTasks = computed(() => props.tasks.filter((task) => isActiveJobStatus(task.status)));
const leadActiveTask = computed<FloatingTaskItem | null>(() => activeTasks.value[0] ?? null);
const hasFinishedTasks = computed(() => props.tasks.some((task) => isTerminalJobStatus(task.status)));
const hasFailedTask = computed(() => props.tasks.some((task) => task.status === "failed"));

const capsuleBorderClass = computed(() => {
  if (leadActiveTask.value) {
    return "border-[var(--el-color-primary-light-5)]";
  }
  if (props.hasAttention && hasFailedTask.value) {
    return "border-[var(--el-color-danger-light-5)]";
  }
  if (props.hasAttention) {
    return "border-[var(--el-color-warning-light-5)]";
  }
  return "border-[var(--el-border-color)]";
});

const idleIconClass = computed(() => {
  if (props.hasAttention && hasFailedTask.value) {
    return "text-[var(--el-color-danger)]";
  }
  if (props.hasAttention) {
    return "text-[var(--el-color-warning)]";
  }
  return "text-[var(--el-text-color-secondary)]";
});

function toPercentage(progress: number | null): number {
  return progress === null ? 50 : Math.max(0, Math.min(100, Math.round(progress * 100)));
}

function statusTagType(status: JobStatus): "primary" | "success" | "danger" | "info" | "warning" {
  switch (status) {
    case "running":
      return "primary";
    case "completed":
      return "success";
    case "failed":
      return "danger";
    case "cancelled":
      return "warning";
    default:
      return "info";
  }
}

watch([visible, () => props.hasAttention], ([isOpen, attention]) => {
  if (isOpen && attention) {
    emit("open");
  }
});
</script>

<template>
  <div class="fixed right-6 bottom-6 z-40">
    <el-popover v-model:visible="visible" placement="top-end" :width="420" trigger="click" :offset="10">
      <template #reference>
        <button
          type="button"
          :class="[
            'flex cursor-pointer items-center gap-2.5 rounded-full border bg-[var(--el-bg-color-overlay)] px-3.5 py-2 text-xs text-[var(--el-text-color-primary)] shadow-lg transition hover:border-[var(--el-color-primary)]',
            capsuleBorderClass,
          ]"
        >
          <template v-if="leadActiveTask">
            <el-icon class="animate-spin text-[var(--el-color-primary)]" :size="14">
              <Loading />
            </el-icon>
            <span class="max-w-44 truncate font-medium">{{ leadActiveTask.title }}</span>
            <el-progress
              :percentage="toPercentage(leadActiveTask.progressPercent)"
              :indeterminate="leadActiveTask.progressPercent === null"
              :stroke-width="6"
              :show-text="false"
              class="w-24"
            />
            <el-tag v-if="activeTasks.length > 1" size="small" round type="primary" effect="light">
              +{{ activeTasks.length - 1 }}
            </el-tag>
          </template>

          <template v-else>
            <el-icon :class="idleIconClass" :size="14">
              <WarningFilled v-if="hasAttention" />
              <List v-else />
            </el-icon>
            <span class="font-medium">{{ dockTitle }}</span>
            <el-tag
              v-if="tasks.length > 0"
              size="small"
              round
              :type="hasAttention ? (hasFailedTask ? 'danger' : 'warning') : 'info'"
              effect="plain"
            >
              {{ tasks.length }}
            </el-tag>
          </template>
        </button>
      </template>

      <div class="flex flex-col gap-2">
        <div class="flex items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <span class="text-sm font-semibold text-[var(--el-text-color-primary)]">{{ dockTitle }}</span>
            <el-tag v-if="activeTasks.length > 0" size="small" type="primary" effect="light" round>
              {{ activeTasks.length }}
            </el-tag>
          </div>
          <el-button
            link
            type="primary"
            size="small"
            :disabled="!hasFinishedTasks"
            :loading="cleaning"
            @click="emit('cleanup')"
          >
            {{ t("tasks.cleanup") }}
          </el-button>
        </div>

        <el-divider class="my-1!" />

        <el-scrollbar v-if="tasks.length > 0" max-height="360px">
          <div class="flex flex-col gap-2.5 pr-1">
            <div
              v-for="task in tasks"
              :key="task.id"
              class="flex flex-col gap-1.5 rounded-md border border-[var(--el-border-color-lighter)] bg-[var(--el-fill-color-blank)] p-3"
            >
              <div class="flex items-start justify-between gap-2">
                <span class="min-w-0 flex-1 truncate text-sm font-medium text-[var(--el-text-color-primary)]">
                  {{ task.title }}
                </span>
                <el-tag size="small" :type="statusTagType(task.status)" effect="light">
                  {{ t(`tasks.status.${task.status}`) }}
                </el-tag>
              </div>

              <div v-if="isActiveJobStatus(task.status)" class="flex flex-col gap-1">
                <el-progress
                  :percentage="toPercentage(task.progressPercent)"
                  :indeterminate="task.progressPercent === null"
                  :stroke-width="6"
                />
                <div v-if="task.progressMeta" class="text-xs text-[var(--el-text-color-secondary)]">
                  {{ task.progressMeta }}
                </div>
              </div>

              <div
                v-if="task.message"
                class="truncate text-xs text-[var(--el-text-color-regular)]"
                :title="task.message"
              >
                {{ task.message }}
              </div>

              <div v-if="task.stats.length > 0" class="flex flex-wrap gap-1.5">
                <el-tag v-for="stat in task.stats" :key="stat" size="small" type="info" effect="plain">
                  {{ stat }}
                </el-tag>
              </div>

              <el-alert v-if="task.error" type="error" :title="task.error" :closable="false" show-icon />

              <el-alert
                v-if="task.warnings.length > 0"
                type="warning"
                :title="t('tasks.warningsTitle', { count: task.warnings.length })"
                :closable="false"
                show-icon
              >
                <ul class="m-0 list-disc pl-4 text-xs">
                  <li v-for="(warning, idx) in task.warnings.slice(0, MAX_INLINE_WARNINGS)" :key="idx">
                    {{ warning }}
                  </li>
                  <li v-if="task.warnings.length > MAX_INLINE_WARNINGS">
                    {{ t("tasks.moreWarnings", { count: task.warnings.length - MAX_INLINE_WARNINGS }) }}
                  </li>
                </ul>
              </el-alert>

              <div class="text-right text-[11px] text-[var(--el-text-color-placeholder)]">
                {{ task.timeLabel }}
              </div>
            </div>
          </div>
        </el-scrollbar>

        <el-empty v-else :image-size="48" :description="t('tasks.empty')" />
      </div>
    </el-popover>
  </div>
</template>
