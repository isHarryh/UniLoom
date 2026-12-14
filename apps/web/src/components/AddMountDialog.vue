<script setup lang="ts">
import { ElMessage, type FormInstance, type FormRules } from "element-plus";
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

const formRef = ref<FormInstance>();
const submitting = ref(false);

const form = reactive({
  path: "",
  mount_point: "",
  priority: 0,
});

const rules: FormRules = {
  path: [
    {
      required: true,
      whitespace: true,
      message: () => t("overview.addMountDialog.pathRequired"),
      trigger: "blur",
    },
  ],
};

watch(
  () => props.modelValue,
  (visible) => {
    if (visible) {
      form.path = "";
      form.mount_point = "";
      form.priority = 0;
    }
  },
);

async function handleSubmit(): Promise<void> {
  if (!formRef.value) {
    return;
  }
  const valid = await formRef.value.validate().catch(() => false);
  if (!valid) {
    return;
  }

  submitting.value = true;
  try {
    await workspacesStore.addMount(props.workspaceId, {
      path: form.path.trim(),
      mount_point: form.mount_point.trim(),
      priority: Number.isFinite(form.priority) ? Math.trunc(form.priority) : 0,
    });
    ElMessage.success(t("overview.mountAddedToast"));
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
    :title="t('overview.addMountDialog.title')"
    width="520px"
    destroy-on-close
    :close-on-click-modal="!submitting"
    :close-on-press-escape="!submitting"
    :show-close="!submitting"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
      <el-form-item :label="t('overview.addMountDialog.pathLabel')" prop="path">
        <el-input v-model="form.path" :placeholder="t('overview.addMountDialog.pathPlaceholder')" clearable />
      </el-form-item>

      <el-form-item :label="t('overview.addMountDialog.mountPointLabel')" prop="mount_point">
        <el-input
          v-model="form.mount_point"
          :placeholder="t('overview.addMountDialog.mountPointPlaceholder')"
          clearable
        />
      </el-form-item>

      <el-form-item :label="t('overview.addMountDialog.priorityLabel')" prop="priority">
        <div class="flex w-full flex-col gap-1">
          <el-input-number v-model="form.priority" :precision="0" controls-position="right" />
          <div class="text-xs text-[var(--el-text-color-secondary)]">
            {{ t("overview.addMountDialog.priorityHint") }}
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
          {{ t("overview.addMountDialog.confirm") }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>
