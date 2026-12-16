<script setup lang="ts">
import { Refresh, Search, WarningFilled } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { storeToRefs } from "pinia";
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { extractErrorMessage, type PluginInfo, type ProbeResult, type WorkspaceSummary } from "@/api/client";
import { usePluginsStore } from "@/stores/plugins";
import { useWorkspacesStore } from "@/stores/workspaces";

const props = defineProps<{
  modelValue: boolean;
  workspace: WorkspaceSummary;
  workspaceBusy: boolean;
  hasIndexedSnapshots: boolean;
}>();

const emit = defineEmits<{
  "update:modelValue": [value: boolean];
}>();

const { t } = useI18n();
const pluginsStore = usePluginsStore();
const workspacesStore = useWorkspacesStore();

const { plugins, loading: loadingPlugins } = storeToRefs(pluginsStore);

const selectedPluginId = ref<string | null>(null);
const probeResults = ref<ProbeResult[]>([]);
const hasProbed = ref(false);
const probing = ref(false);
const submitting = ref(false);
const listError = ref("");
const probeError = ref("");

let dialogSessionId = 0;

const currentPluginId = computed<string | null>(() => props.workspace.plugin_id ?? null);
const hasMounts = computed<boolean>(() => (props.workspace.mounts?.length ?? 0) > 0);
const isCurrentPluginMissing = computed<boolean>(() => pluginsStore.isPluginMissing(currentPluginId.value));

const probeByPluginId = computed<Record<string, ProbeResult>>(() => {
  const map: Record<string, ProbeResult> = {};
  for (const item of probeResults.value) {
    map[item.plugin_id] = item;
  }
  return map;
});

const orderedPlugins = computed<PluginInfo[]>(() => {
  if (!hasProbed.value || probeResults.value.length === 0) {
    return plugins.value;
  }
  const byId = new Map(plugins.value.map((item) => [item.plugin_id, item]));
  const ordered: PluginInfo[] = [];
  for (const result of probeResults.value) {
    const plugin = byId.get(result.plugin_id);
    if (plugin) {
      ordered.push(plugin);
      byId.delete(result.plugin_id);
    }
  }
  for (const remaining of byId.values()) {
    ordered.push(remaining);
  }
  return ordered;
});

const matchedCount = computed<number>(() => probeResults.value.filter((item) => item.matched).length);

const probeDisabledReason = computed<string>(() => {
  if (plugins.value.length === 0) {
    return t("overview.pluginDialog.probeDisabledNoPlugins");
  }
  if (!hasMounts.value) {
    return t("overview.pluginDialog.probeDisabledNoMounts");
  }
  return "";
});

const canProbe = computed<boolean>(
  () => plugins.value.length > 0 && hasMounts.value && !loadingPlugins.value && !probing.value && !submitting.value,
);

const canSubmit = computed<boolean>(
  () => selectedPluginId.value !== currentPluginId.value && !props.workspaceBusy && !submitting.value,
);

function formatProbeScore(score: number | undefined): string {
  const value = typeof score === "number" && Number.isFinite(score) ? score : 0;
  if (value >= 0 && value <= 1) {
    return `${Number((value * 100).toFixed(1))}%`;
  }
  return value.toFixed(2);
}

async function runProbe(sessionId = dialogSessionId): Promise<void> {
  probing.value = true;
  probeError.value = "";
  try {
    const results = await pluginsStore.probeWorkspace(props.workspace.id);
    if (sessionId !== dialogSessionId || !props.modelValue) {
      return;
    }
    probeResults.value = results;
    hasProbed.value = true;
  } catch (error) {
    if (sessionId !== dialogSessionId || !props.modelValue) {
      return;
    }
    probeResults.value = [];
    hasProbed.value = false;
    probeError.value = extractErrorMessage(error, t("common.unknownError"));
  } finally {
    if (sessionId === dialogSessionId) {
      probing.value = false;
    }
  }
}

async function initializeDialog(): Promise<void> {
  const sessionId = ++dialogSessionId;
  listError.value = "";
  try {
    const discovered = await pluginsStore.fetchPlugins(true);
    if (sessionId !== dialogSessionId || !props.modelValue) {
      return;
    }
    if (discovered.length > 0 && hasMounts.value) {
      await runProbe(sessionId);
    }
  } catch (error) {
    if (sessionId !== dialogSessionId || !props.modelValue) {
      return;
    }
    listError.value = extractErrorMessage(error, t("common.unknownError"));
  }
}

async function handleSubmit(): Promise<void> {
  submitting.value = true;
  try {
    const targetPluginId = selectedPluginId.value;
    await workspacesStore.setWorkspacePlugin(props.workspace.id, {
      plugin_id: targetPluginId,
    });
    const pipeline = pluginsStore.resolvePipelineLabel(targetPluginId, t("workspaces.builtInPipeline"));
    if (props.hasIndexedSnapshots) {
      ElMessage.success({
        message: t("overview.pluginDialog.boundReindexHintToast", { pipeline }),
        duration: 5000,
      });
    } else {
      ElMessage.success(t("overview.pluginDialog.boundToast", { pipeline }));
    }
    emit("update:modelValue", false);
  } catch (error) {
    ElMessage.error(extractErrorMessage(error, t("common.unknownError")));
  } finally {
    submitting.value = false;
  }
}

watch(
  () => props.modelValue,
  (visible) => {
    if (visible) {
      selectedPluginId.value = props.workspace.plugin_id ?? null;
      probeResults.value = [];
      hasProbed.value = false;
      probing.value = false;
      listError.value = "";
      probeError.value = "";
      void initializeDialog();
    } else {
      dialogSessionId++;
    }
  },
);
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    :title="t('overview.pluginDialog.title')"
    width="min(640px, 92vw)"
    destroy-on-close
    :close-on-click-modal="!submitting"
    :close-on-press-escape="!submitting"
    :show-close="!submitting"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="flex flex-col gap-4">
      <el-alert
        v-if="workspaceBusy"
        type="info"
        :title="t('overview.pluginManageDisabledBusy')"
        :closable="false"
        show-icon
      />

      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="text-xs text-[var(--el-text-color-secondary)]">
          {{ t("overview.pluginDialog.description") }}
        </div>
        <el-tooltip :disabled="!probeDisabledReason" :content="probeDisabledReason" placement="top">
          <span>
            <el-button
              size="small"
              plain
              type="primary"
              :icon="hasProbed ? Refresh : Search"
              :loading="probing"
              :disabled="!canProbe"
              @click="runProbe()"
            >
              {{ hasProbed ? t("overview.pluginDialog.reprobeButton") : t("overview.pluginDialog.probeButton") }}
            </el-button>
          </span>
        </el-tooltip>
      </div>

      <el-alert v-if="listError" type="error" :title="listError" :closable="false" show-icon>
        <template #default>
          <div class="mt-2">
            <el-button
              size="small"
              type="primary"
              plain
              :loading="loadingPlugins"
              :disabled="loadingPlugins || probing"
              @click="initializeDialog()"
            >
              {{ t("common.retry") }}
            </el-button>
          </div>
        </template>
      </el-alert>

      <el-alert v-if="probeError" type="warning" :title="probeError" :closable="false" show-icon />

      <div v-if="hasProbed && !probeError && plugins.length > 0" class="text-xs text-[var(--el-text-color-secondary)]">
        {{
          matchedCount > 0
            ? t("overview.pluginDialog.probeSummaryMatched", { matched: matchedCount, total: plugins.length })
            : t("overview.pluginDialog.probeSummaryNone", { total: plugins.length })
        }}
      </div>

      <fieldset v-loading="loadingPlugins" class="m-0 flex min-w-0 flex-col gap-2.5 border-0 p-0">
        <div
          v-if="isCurrentPluginMissing && currentPluginId"
          class="flex items-start justify-between gap-3 rounded-lg border px-4 py-3"
          :class="
            selectedPluginId === currentPluginId
              ? 'border-[var(--el-color-warning)] bg-[var(--el-color-warning-light-9)]'
              : 'border-[var(--el-border-color)] bg-[var(--el-fill-color-lighter)] opacity-80'
          "
        >
          <div class="flex min-w-0 flex-1 items-start gap-2.5">
            <el-icon class="mt-0.5 shrink-0 text-[var(--el-color-warning)]" :size="16">
              <WarningFilled />
            </el-icon>
            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center gap-2">
                <code class="text-sm font-medium text-[var(--el-text-color-primary)]">{{ currentPluginId }}</code>
                <el-tag type="warning" size="small" effect="light">
                  {{ t("overview.pluginMissingTag") }}
                </el-tag>
                <el-tag type="info" size="small" effect="plain">
                  {{ t("overview.pluginDialog.currentBadge") }}
                </el-tag>
              </div>
              <div class="mt-1 text-xs text-[var(--el-text-color-secondary)]">
                {{ t("overview.pluginDialog.missingPluginHint") }}
              </div>
            </div>
          </div>
        </div>

        <label
          class="box-border flex w-full cursor-pointer items-start gap-3 rounded-lg border px-4 py-3 text-left transition-colors"
          :class="
            selectedPluginId === null
              ? 'border-[var(--el-color-primary)] bg-[var(--el-color-primary-light-9)]'
              : 'border-[var(--el-border-color)] bg-[var(--el-bg-color)] hover:border-[var(--el-color-primary-light-5)]'
          "
        >
          <input
            type="radio"
            name="workspace-plugin-pipeline"
            class="sr-only"
            :checked="selectedPluginId === null"
            :disabled="submitting"
            @change="selectedPluginId = null"
          >
          <span
            class="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border"
            :class="
              selectedPluginId === null ? 'border-[var(--el-color-primary)]' : 'border-[var(--el-border-color-darker)]'
            "
          >
            <span v-if="selectedPluginId === null" class="h-2 w-2 rounded-full bg-[var(--el-color-primary)]" />
          </span>

          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium text-[var(--el-text-color-primary)]">
                {{ t("workspaces.builtInPipeline") }}
              </span>
              <el-tag type="info" size="small" effect="plain">
                {{ t("overview.pluginDialog.builtInBadge") }}
              </el-tag>
              <el-tag v-if="currentPluginId === null" type="success" size="small" effect="plain">
                {{ t("overview.pluginDialog.currentBadge") }}
              </el-tag>
            </div>
            <div class="mt-1 text-xs text-[var(--el-text-color-secondary)]">
              {{ t("overview.pluginDialog.builtInDescription") }}
            </div>
          </div>
        </label>

        <template v-if="orderedPlugins.length > 0">
          <div class="pt-1 text-xs font-medium text-[var(--el-text-color-secondary)]">
            {{ t("overview.pluginDialog.installedSectionTitle", { count: orderedPlugins.length }) }}
          </div>

          <label
            v-for="plugin in orderedPlugins"
            :key="plugin.plugin_id"
            class="box-border flex w-full cursor-pointer items-start gap-3 rounded-lg border px-4 py-3 text-left transition-colors"
            :class="
              selectedPluginId === plugin.plugin_id
                ? 'border-[var(--el-color-primary)] bg-[var(--el-color-primary-light-9)]'
                : 'border-[var(--el-border-color)] bg-[var(--el-bg-color)] hover:border-[var(--el-color-primary-light-5)]'
            "
          >
            <input
              type="radio"
              name="workspace-plugin-pipeline"
              class="sr-only"
              :value="plugin.plugin_id"
              :checked="selectedPluginId === plugin.plugin_id"
              :disabled="submitting"
              @change="selectedPluginId = plugin.plugin_id"
            >
            <span
              class="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border"
              :class="
                selectedPluginId === plugin.plugin_id
                  ? 'border-[var(--el-color-primary)]'
                  : 'border-[var(--el-border-color-darker)]'
              "
            >
              <span
                v-if="selectedPluginId === plugin.plugin_id"
                class="h-2 w-2 rounded-full bg-[var(--el-color-primary)]"
              />
            </span>

            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="text-sm font-medium text-[var(--el-text-color-primary)]">
                    {{ plugin.display_name }}
                  </span>
                  <code class="text-xs text-[var(--el-text-color-secondary)]">{{ plugin.plugin_id }}</code>
                  <el-tag size="small" type="info" effect="plain">v{{ plugin.version }}</el-tag>
                  <el-tag v-if="currentPluginId === plugin.plugin_id" type="success" size="small" effect="plain">
                    {{ t("overview.pluginDialog.currentBadge") }}
                  </el-tag>
                </div>

                <div v-if="probeByPluginId[plugin.plugin_id]" class="flex items-center gap-1.5">
                  <el-tag v-if="probeByPluginId[plugin.plugin_id]?.matched" type="success" size="small" effect="light">
                    {{
                      t("overview.pluginDialog.probeMatchedBadge", {
                        score: formatProbeScore(probeByPluginId[plugin.plugin_id]?.score),
                      })
                    }}
                  </el-tag>
                  <el-tag v-else type="info" size="small" effect="plain">
                    {{ t("overview.pluginDialog.probeUnmatchedBadge") }}
                  </el-tag>
                </div>
              </div>

              <div
                v-if="probeByPluginId[plugin.plugin_id]?.reason"
                class="mt-1.5 text-xs text-[var(--el-text-color-secondary)]"
              >
                {{ probeByPluginId[plugin.plugin_id]?.reason }}
              </div>
            </div>
          </label>
        </template>

        <div
          v-else-if="!loadingPlugins && !listError"
          class="rounded-lg border border-dashed border-[var(--el-border-color)] bg-[var(--el-fill-color-lighter)] px-4 py-3 text-xs text-[var(--el-text-color-secondary)]"
        >
          <div class="font-medium text-[var(--el-text-color-primary)]">
            {{ t("overview.pluginDialog.emptyInstalledTitle") }}
          </div>
        </div>
      </fieldset>
    </div>

    <template #footer>
      <div class="flex justify-end gap-2">
        <el-button :disabled="submitting" @click="emit('update:modelValue', false)">
          {{ t("common.cancel") }}
        </el-button>
        <el-button type="primary" :loading="submitting" :disabled="!canSubmit" @click="handleSubmit">
          {{ t("overview.pluginDialog.confirm") }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>
