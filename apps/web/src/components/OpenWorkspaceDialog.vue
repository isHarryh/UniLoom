<script setup lang="ts">
import { Delete, Plus } from "@element-plus/icons-vue";
import { ElMessage, type FormInstance, type FormRules } from "element-plus";
import { reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { type AddMountInput, extractErrorMessage, type WorkspaceSummary } from "@/api/client";
import { useWorkspacesStore } from "@/stores/workspaces";

interface MountDraft {
  key: number;
  path: string;
  mount_point: string;
  priority: number;
}

const props = defineProps<{
  modelValue: boolean;
}>();

const emit = defineEmits<{
  "update:modelValue": [value: boolean];
  opened: [workspace: WorkspaceSummary];
}>();

const { t } = useI18n();
const workspacesStore = useWorkspacesStore();

const formRef = ref<FormInstance>();
const submitting = ref(false);
let mountKeyCounter = 1;

const form = reactive({
  workspace_dir: "",
  name: "",
  mount_self: false,
  mounts: [] as MountDraft[],
});

const rules: FormRules = {
  workspace_dir: [
    {
      required: true,
      whitespace: true,
      message: () => t("workspaces.openDialog.dirRequired"),
      trigger: "blur",
    },
  ],
};

watch(
  () => props.modelValue,
  (visible) => {
    if (visible) {
      form.workspace_dir = "";
      form.name = "";
      form.mount_self = false;
      form.mounts = [];
    }
  },
);

function addMountRow(): void {
  form.mounts.push({
    key: mountKeyCounter++,
    path: "",
    mount_point: "",
    priority: form.mounts.length * 10,
  });
}

function removeMountRow(key: number): void {
  form.mounts = form.mounts.filter((item) => item.key !== key);
}

async function handleSubmit(): Promise<void> {
  if (!formRef.value) {
    return;
  }
  const valid = await formRef.value.validate().catch(() => false);
  if (!valid) {
    return;
  }

  const parsedMounts: AddMountInput[] = [];
  for (const item of form.mounts) {
    const trimmedPath = item.path.trim();
    if (!trimmedPath) {
      ElMessage.warning(t("workspaces.openDialog.mountPathRequired"));
      return;
    }
    parsedMounts.push({
      path: trimmedPath,
      mount_point: item.mount_point.trim(),
      priority: Number.isFinite(item.priority) ? Math.trunc(item.priority) : 0,
    });
  }

  submitting.value = true;
  try {
    const opened = await workspacesStore.openWorkspace({
      workspace_dir: form.workspace_dir.trim(),
      name: form.name.trim() || null,
      create_if_missing: true,
      mount_self: form.mount_self,
      mounts: parsedMounts,
    });
    ElMessage.success(t("workspaces.openedToast", { name: opened.name }));
    emit("update:modelValue", false);
    emit("opened", opened);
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
    :title="t('workspaces.openDialog.title')"
    width="640px"
    destroy-on-close
    :close-on-click-modal="!submitting"
    :close-on-press-escape="!submitting"
    :show-close="!submitting"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
      <el-form-item :label="t('workspaces.openDialog.workspaceDirLabel')" prop="workspace_dir">
        <el-input
          v-model="form.workspace_dir"
          :placeholder="t('workspaces.openDialog.workspaceDirPlaceholder')"
          clearable
        />
        <div class="mt-1 text-xs text-[var(--el-text-color-secondary)]">
          {{ t("workspaces.openDialog.workspaceDirHint") }}
        </div>
      </el-form-item>

      <el-form-item :label="t('workspaces.openDialog.nameLabel')" prop="name">
        <el-input v-model="form.name" :placeholder="t('workspaces.openDialog.namePlaceholder')" clearable />
      </el-form-item>

      <div class="mb-4">
        <el-checkbox v-model="form.mount_self">
          {{ t("workspaces.openDialog.mountSelfLabel") }}
        </el-checkbox>
      </div>

      <el-form-item :label="t('workspaces.openDialog.mountsLabel')">
        <div class="flex w-full flex-col gap-2">
          <div
            v-for="item in form.mounts"
            :key="item.key"
            class="grid grid-cols-[1fr_140px_100px_auto] items-center gap-2"
          >
            <el-input v-model="item.path" :placeholder="t('workspaces.openDialog.mountPathPlaceholder')" />
            <el-input v-model="item.mount_point" :placeholder="t('workspaces.openDialog.mountPointPlaceholder')" />
            <el-input-number
              v-model="item.priority"
              :precision="0"
              controls-position="right"
              class="w-full!"
              :placeholder="t('workspaces.openDialog.priorityPlaceholder')"
            />
            <el-button type="danger" plain :icon="Delete" circle @click="removeMountRow(item.key)" />
          </div>

          <div>
            <el-button plain size="small" :icon="Plus" @click="addMountRow">
              {{ t("workspaces.openDialog.addMountButton") }}
            </el-button>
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
          {{ t("workspaces.openDialog.confirm") }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>
