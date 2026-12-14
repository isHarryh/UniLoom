<script setup lang="ts">
import { ElMessage } from "element-plus";
import { reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { extractErrorMessage } from "@/api/client";
import { useWorkspacesStore } from "@/stores/workspaces";

const props = defineProps<{
  modelValue: boolean;
  workspaceId: string;
}>();

const emit = defineEmits<{
  "update:modelValue": [value: boolean];
}>();

const { t } = useI18n();
const workspacesStore = useWorkspacesStore();

const submitting = ref(false);

const form = reactive({
  label: "",
  version_tag: "",
  auto_index: true,
});

watch(
  () => props.modelValue,
  (visible) => {
    if (visible) {
      form.label = "";
      form.version_tag = "";
      form.auto_index = true;
    }
  },
);

async function handleSubmit(): Promise<void> {
  submitting.value = true;
  try {
    await workspacesStore.scanWorkspace(props.workspaceId, {
      label: form.label.trim() || null,
      version_tag: form.version_tag.trim() || null,
      auto_index: form.auto_index,
    });
    ElMessage.info(t("overview.scanStartedToast"));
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
    :title="t('overview.scanDialog.title')"
    width="500px"
    destroy-on-close
    :close-on-click-modal="!submitting"
    :close-on-press-escape="!submitting"
    :show-close="!submitting"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <el-form :model="form" label-position="top">
      <el-form-item :label="t('overview.scanDialog.labelLabel')">
        <el-input v-model="form.label" :placeholder="t('overview.scanDialog.labelPlaceholder')" clearable />
      </el-form-item>

      <el-form-item :label="t('overview.scanDialog.versionTagLabel')">
        <el-input v-model="form.version_tag" :placeholder="t('overview.scanDialog.versionTagPlaceholder')" clearable />
      </el-form-item>

      <el-form-item>
        <div class="flex w-full flex-col gap-1">
          <div class="flex items-center justify-between gap-3">
            <span class="text-sm text-[var(--el-text-color-regular)]">
              {{ t("overview.scanDialog.autoIndexLabel") }}
            </span>
            <el-switch v-model="form.auto_index" />
          </div>
          <div class="text-xs text-[var(--el-text-color-secondary)]">
            {{ t("overview.scanDialog.autoIndexHint") }}
          </div>
        </div>
      </el-form-item>
    </el-form>

    <template #footer>
      <div class="flex justify-end gap-2">
        <el-button :disabled="submitting" @click="emit('update:modelValue', false)">
          {{ t("common.cancel") }}
        </el-button>
        <el-button type="primary" :loading="submitting" @click="handleSubmit">
          {{ t("overview.scanDialog.confirm") }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>
