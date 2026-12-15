<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { extractErrorMessage, type LogicalAssetType } from "@/api/client";
import { useAssetsStore } from "@/stores/assets";

type ExportScope = "selected" | "filtered";

const props = defineProps<{
  modelValue: boolean;
  workspaceId: string;
  snapshotId: string;
  selectedIds: number[];
  activeAssetType: LogicalAssetType | null;
  activeQuery: string;
  filteredTotal: number;
  singleAsset?: { id: number; name: string } | null;
}>();

const emit = defineEmits<{
  "update:modelValue": [value: boolean];
}>();

const { t } = useI18n();
const assetsStore = useAssetsStore();

const submitting = ref(false);
const validationError = ref("");

const form = reactive<{
  scope: ExportScope;
  outputDir: string;
}>({
  scope: "filtered",
  outputDir: "",
});

const targetIds = computed<number[]>(() => (props.singleAsset ? [props.singleAsset.id] : props.selectedIds));
const hasSelection = computed(() => targetIds.value.length > 0);
const canExportFiltered = computed(() => props.filteredTotal > 0);

const filterSummary = computed(() => {
  const parts: string[] = [];
  if (props.activeAssetType) {
    parts.push(`${t("assets.filters.type")}: ${t(`assets.types.${props.activeAssetType}`)}`);
  }
  if (props.activeQuery) {
    parts.push(`${t("assets.filters.search")}: "${props.activeQuery}"`);
  }
  return parts.length > 0 ? parts.join(" · ") : t("assets.exportDialog.allInSnapshot");
});

watch(
  () => props.modelValue,
  (visible) => {
    if (visible) {
      validationError.value = "";
      form.scope = hasSelection.value ? "selected" : "filtered";
    }
  },
);

async function handleSubmit(): Promise<void> {
  if (submitting.value) {
    return;
  }
  const trimmedDir = form.outputDir.trim();
  if (!trimmedDir) {
    validationError.value = t("assets.exportDialog.outputDirRequired");
    return;
  }
  validationError.value = "";
  submitting.value = true;

  try {
    const payload =
      form.scope === "selected"
        ? {
            output_dir: trimmedDir,
            snapshot_id: props.snapshotId,
            asset_ids: [...targetIds.value],
            query: "",
          }
        : {
            output_dir: trimmedDir,
            snapshot_id: props.snapshotId,
            asset_type: props.activeAssetType,
            query: props.activeQuery,
          };
    await assetsStore.startExportJob(props.workspaceId, payload);
    ElMessage.info(t("assets.exportDialog.startedToast"));
    emit("update:modelValue", false);
  } catch (error) {
    ElMessage.error(extractErrorMessage(error, t("common.unknownError")));
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    :title="t('assets.exportDialog.title')"
    width="540px"
    destroy-on-close
    :close-on-click-modal="!submitting"
    :close-on-press-escape="!submitting"
    :show-close="!submitting"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <el-form :model="form" label-position="top" @submit.prevent="handleSubmit">
      <el-form-item :label="t('assets.exportDialog.scopeLabel')">
        <el-radio-group v-model="form.scope" class="flex flex-col! items-start! gap-2">
          <el-radio value="selected" :disabled="!hasSelection" class="mr-0!">
            <span v-if="singleAsset">
              {{ t("assets.exportDialog.scopeSingle", { name: singleAsset.name }) }}
            </span>
            <span v-else>
              {{ t("assets.exportDialog.scopeSelected", { count: selectedIds.length }) }}
            </span>
          </el-radio>
          <el-radio value="filtered" :disabled="!canExportFiltered" class="mr-0!">
            <span>
              {{ t("assets.exportDialog.scopeFiltered", { count: filteredTotal }) }}
            </span>
          </el-radio>
        </el-radio-group>
        <div v-if="form.scope === 'filtered'" class="mt-1.5 text-xs text-[var(--el-text-color-secondary)]">
          {{ t("assets.exportDialog.filterSummaryPrefix") }}{{ filterSummary }}
        </div>
      </el-form-item>

      <el-form-item :label="t('assets.exportDialog.outputDirLabel')" required :error="validationError || undefined">
        <el-input
          v-model="form.outputDir"
          :disabled="submitting"
          :placeholder="t('assets.exportDialog.outputDirPlaceholder')"
          clearable
          @input="validationError = ''"
        />
        <div class="mt-1 text-xs text-[var(--el-text-color-secondary)]">
          {{ t("assets.exportDialog.outputDirHint") }}
        </div>
      </el-form-item>
    </el-form>

    <template #footer>
      <div class="flex justify-end gap-2">
        <el-button :disabled="submitting" @click="emit('update:modelValue', false)">
          {{ t("common.cancel") }}
        </el-button>
        <el-button type="primary" :loading="submitting" @click="handleSubmit">
          {{ t("assets.exportDialog.confirm") }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>
