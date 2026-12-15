<script setup lang="ts">
import { Folder, FolderOpened } from "@element-plus/icons-vue";
import { ElMessage, type LoadFunction, type TreeInstance } from "element-plus";
import { nextTick, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { extractErrorMessage, type VfsTreeNode } from "@/api/client";
import { useVfsStore } from "@/stores/vfs";

const ROOT_NODE_KEY = "__root__";

interface VfsTreeViewNode {
  key: string;
  name: string;
  path: string;
  has_subdirectories: boolean;
  children_count: number | null;
  isRoot?: boolean;
}

const props = defineProps<{
  workspaceId: string;
  snapshotId: string;
  currentPath: string;
  reloadKey: number;
}>();

const emit = defineEmits<{
  select: [path: string];
}>();

const { t } = useI18n();
const vfsStore = useVfsStore();

const treeRef = ref<TreeInstance | null>(null);

const treeProps = {
  label: "name",
  isLeaf: (data: Record<string, unknown>) => !(data as unknown as VfsTreeViewNode).has_subdirectories,
};

function toViewNode(item: VfsTreeNode): VfsTreeViewNode {
  return {
    key: item.path,
    name: item.name,
    path: item.path,
    has_subdirectories: item.has_subdirectories,
    children_count: item.children_count,
  };
}

const loadTreeNode: LoadFunction = (node, resolve, reject) => {
  if (node.level === 0) {
    resolve([
      {
        key: ROOT_NODE_KEY,
        name: "",
        path: "",
        has_subdirectories: true,
        children_count: null,
        isRoot: true,
      },
    ]);
    void nextTick(syncCurrentKey);
    return;
  }

  const targetWorkspaceId = props.workspaceId;
  const targetSnapshotId = props.snapshotId;
  const targetReloadKey = props.reloadKey;
  const parentPath = String((node.data as VfsTreeViewNode).path ?? "");

  void vfsStore
    .fetchTree(targetWorkspaceId, {
      snapshot_id: targetSnapshotId,
      path: parentPath,
    })
    .then((nodes) => {
      if (
        targetWorkspaceId !== props.workspaceId ||
        targetSnapshotId !== props.snapshotId ||
        targetReloadKey !== props.reloadKey
      ) {
        reject();
        return;
      }
      resolve(nodes.map(toViewNode));
      void nextTick(syncCurrentKey);
    })
    .catch((error) => {
      if (
        targetWorkspaceId === props.workspaceId &&
        targetSnapshotId === props.snapshotId &&
        targetReloadKey === props.reloadKey
      ) {
        ElMessage.error(extractErrorMessage(error, t("common.unknownError")));
      }
      reject();
    });
};

function syncCurrentKey(): void {
  const tree = treeRef.value;
  if (!tree) {
    return;
  }
  const targetKey = props.currentPath || ROOT_NODE_KEY;
  if (tree.getNode(targetKey)) {
    tree.setCurrentKey(targetKey, false);
  } else {
    tree.setCurrentKey(undefined);
  }
}

function handleNodeClick(data: VfsTreeViewNode): void {
  emit("select", data.path);
}

watch(
  () => props.currentPath,
  () => {
    syncCurrentKey();
  },
);
</script>

<template>
  <div class="h-full min-h-0 overflow-y-auto p-2">
    <el-tree
      :key="`${workspaceId}:${snapshotId}:${reloadKey}`"
      ref="treeRef"
      lazy
      :load="loadTreeNode"
      node-key="key"
      :default-expanded-keys="[ROOT_NODE_KEY]"
      highlight-current
      :expand-on-click-node="false"
      :props="treeProps"
      @node-click="handleNodeClick"
    >
      <template #default="{ node, data }">
        <div class="flex min-w-0 flex-1 items-center justify-between gap-2 pr-1">
          <div class="flex min-w-0 items-center gap-1.5">
            <el-icon class="shrink-0 text-[var(--el-color-primary)]">
              <FolderOpened v-if="node.expanded" />
              <Folder v-else />
            </el-icon>
            <span class="truncate text-sm" :title="data.isRoot ? '/' : data.path">
              {{ data.isRoot ? t("files.rootDirectory") : data.name }}
            </span>
          </div>
          <span v-if="data.children_count !== null" class="shrink-0 text-xs text-[var(--el-text-color-secondary)]">
            {{ data.children_count }}
          </span>
        </div>
      </template>
    </el-tree>
  </div>
</template>
