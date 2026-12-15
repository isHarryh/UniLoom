<script setup lang="ts">
import { Close, CopyDocument, Download, Link, Refresh } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { computed, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { extractErrorMessage, getAssetPreviewUrl, type LogicalAssetDetail, parseErrorResponse } from "@/api/client";
import { formatBytes } from "@/utils/format";

type PreviewKind = "idle" | "unsupported" | "loading" | "image" | "audio" | "text" | "binary" | "error";

const MAX_TEXT_PREVIEW_BYTES = 256 * 1024;

const props = defineProps<{
  workspaceId: string;
  asset: LogicalAssetDetail | null;
  loading: boolean;
  errorMessage: string;
  exportDisabled: boolean;
  closable?: boolean;
}>();

const emit = defineEmits<{
  retry: [];
  exportSingle: [asset: LogicalAssetDetail];
  inspectObject: [objectId: number];
  close: [];
}>();

const { t } = useI18n();

const previewKind = ref<PreviewKind>("idle");
const previewObjectUrl = ref<string | null>(null);
const previewMime = ref<string>("");
const previewByteSize = ref<number>(0);
const previewText = ref<string>("");
const previewTruncated = ref(false);
const previewError = ref<string>("");
const imageDimensions = ref<{ width: number; height: number } | null>(null);

let abortController: AbortController | null = null;
let previewRequestId = 0;

const activeAsset = computed<LogicalAssetDetail | null>(() =>
  props.loading || props.errorMessage ? null : props.asset,
);

const previewRawUrl = computed(() =>
  activeAsset.value ? getAssetPreviewUrl(props.workspaceId, activeAsset.value.id) : "",
);

const formattedMetadata = computed(() => {
  const metadata = activeAsset.value?.metadata;
  if (!metadata || Object.keys(metadata).length === 0) {
    return "";
  }
  return JSON.stringify(metadata, null, 2);
});

function isTextMime(baseMime: string): boolean {
  return (
    baseMime.startsWith("text/") ||
    baseMime === "application/json" ||
    baseMime.endsWith("+json") ||
    baseMime.endsWith("+xml") ||
    baseMime === "application/xml"
  );
}

function resetPreviewState(nextKind: PreviewKind): void {
  if (abortController) {
    abortController.abort();
    abortController = null;
  }
  if (previewObjectUrl.value) {
    URL.revokeObjectURL(previewObjectUrl.value);
    previewObjectUrl.value = null;
  }
  previewKind.value = nextKind;
  previewMime.value = "";
  previewByteSize.value = 0;
  previewText.value = "";
  previewTruncated.value = false;
  previewError.value = "";
  imageDimensions.value = null;
}

async function loadPreview(): Promise<void> {
  const target = props.asset;
  const requestId = ++previewRequestId;

  if (!target) {
    resetPreviewState("idle");
    return;
  }
  if (!target.previewable) {
    resetPreviewState("unsupported");
    return;
  }

  resetPreviewState("loading");
  const controller = new AbortController();
  abortController = controller;

  try {
    const response = await fetch(getAssetPreviewUrl(props.workspaceId, target.id), {
      signal: controller.signal,
    });
    if (requestId !== previewRequestId) {
      return;
    }
    if (!response.ok) {
      throw await parseErrorResponse(response);
    }

    const rawMime = response.headers.get("content-type") || target.preview_mime || "application/octet-stream";
    const baseMime = rawMime.split(";")[0]?.trim().toLowerCase() ?? "application/octet-stream";
    const blob = await response.blob();
    if (requestId !== previewRequestId) {
      return;
    }

    previewMime.value = baseMime;
    previewByteSize.value = blob.size;

    if (baseMime.startsWith("image/")) {
      previewObjectUrl.value = URL.createObjectURL(blob);
      previewKind.value = "image";
      return;
    }

    if (baseMime.startsWith("audio/")) {
      previewObjectUrl.value = URL.createObjectURL(blob);
      previewKind.value = "audio";
      return;
    }

    if (isTextMime(baseMime)) {
      const truncated = blob.size > MAX_TEXT_PREVIEW_BYTES;
      const slice = truncated ? blob.slice(0, MAX_TEXT_PREVIEW_BYTES) : blob;
      const buffer = await slice.arrayBuffer();
      if (requestId !== previewRequestId) {
        return;
      }
      let decoded = new TextDecoder("utf-8", { fatal: false }).decode(buffer);
      if (!truncated && (baseMime === "application/json" || baseMime.endsWith("+json"))) {
        try {
          decoded = JSON.stringify(JSON.parse(decoded), null, 2);
        } catch {
          // Keep original raw text when JSON parsing fails.
        }
      }
      previewText.value = decoded;
      previewTruncated.value = truncated;
      previewKind.value = "text";
      return;
    }

    previewKind.value = "binary";
  } catch (error) {
    if (controller.signal.aborted || requestId !== previewRequestId) {
      return;
    }
    previewError.value = extractErrorMessage(error, t("assets.preview.loadFailed"));
    previewKind.value = "error";
  } finally {
    if (abortController === controller) {
      abortController = null;
    }
  }
}

function handleImageLoad(event: Event): void {
  const img = event.target as HTMLImageElement | null;
  if (img && img.naturalWidth > 0 && img.naturalHeight > 0) {
    imageDimensions.value = { width: img.naturalWidth, height: img.naturalHeight };
  }
}

async function copyPreviewText(): Promise<void> {
  if (!previewText.value) {
    return;
  }
  try {
    await navigator.clipboard.writeText(previewText.value);
    ElMessage.success(t("assets.preview.copiedToast"));
  } catch {
    ElMessage.error(t("assets.preview.copyFailedToast"));
  }
}

watch(
  [() => props.workspaceId, () => props.asset?.id ?? null, () => props.asset?.previewable ?? false],
  () => {
    void loadPreview();
  },
  { immediate: true },
);

onUnmounted(() => {
  previewRequestId++;
  resetPreviewState("idle");
});
</script>

<template>
  <div class="flex h-full min-h-0 flex-col bg-[var(--el-bg-color)]">
    <div
      class="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--el-border-color-light)] px-4 py-3"
    >
      <span class="min-w-0 truncate text-sm font-medium text-[var(--el-text-color-primary)]">
        {{ activeAsset ? activeAsset.name : t("assets.detail.title") }}
      </span>
      <div class="flex shrink-0 items-center gap-1.5">
        <template v-if="activeAsset">
          <el-button
            v-if="activeAsset.previewable"
            link
            size="small"
            :icon="Link"
            tag="a"
            :href="previewRawUrl"
            target="_blank"
            rel="noopener noreferrer"
          >
            {{ t("assets.preview.openRaw") }}
          </el-button>
          <el-button
            type="primary"
            plain
            size="small"
            :icon="Download"
            :disabled="exportDisabled"
            @click="emit('exportSingle', activeAsset)"
          >
            {{ t("assets.detail.exportSingle") }}
          </el-button>
        </template>
        <el-button
          v-if="closable"
          text
          circle
          size="small"
          :icon="Close"
          :aria-label="t('common.close')"
          @click="emit('close')"
        />
      </div>
    </div>

    <div class="min-h-0 flex-1 overflow-y-auto p-4">
      <div v-if="loading" v-loading="true" class="min-h-[260px]" />

      <el-result
        v-else-if="errorMessage"
        icon="error"
        :title="t('assets.detail.loadErrorTitle')"
        :sub-title="errorMessage"
      >
        <template #extra>
          <el-button type="primary" size="small" :icon="Refresh" @click="emit('retry')">
            {{ t("common.retry") }}
          </el-button>
        </template>
      </el-result>

      <el-empty v-else-if="!activeAsset" :image-size="68" :description="t('assets.detail.emptySelection')" />

      <div v-else class="flex flex-col gap-5 pb-12">
        <div class="flex flex-col gap-2">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="text-sm font-medium text-[var(--el-text-color-primary)]">
              {{ t("assets.preview.sectionTitle") }}
            </span>
            <div class="flex flex-wrap items-center gap-2 text-xs text-[var(--el-text-color-secondary)]">
              <span v-if="imageDimensions">{{ imageDimensions.width }} × {{ imageDimensions.height }}</span>
              <span v-if="previewByteSize > 0">{{ formatBytes(previewByteSize) }}</span>
              <code v-if="previewMime">{{ previewMime }}</code>
            </div>
          </div>

          <div
            v-if="previewKind === 'loading'"
            v-loading="true"
            class="flex h-[220px] items-center justify-center rounded border border-[var(--el-border-color-lighter)] bg-[var(--el-fill-color-blank)]"
          />

          <div
            v-else-if="previewKind === 'unsupported'"
            class="rounded border border-dashed border-[var(--el-border-color)] bg-[var(--el-fill-color-lighter)] px-4 py-8 text-center text-sm text-[var(--el-text-color-secondary)]"
          >
            {{ t("assets.preview.unsupported") }}
          </div>

          <div
            v-else-if="previewKind === 'error'"
            class="flex flex-col items-center gap-3 rounded border border-[var(--el-color-danger-light-5)] bg-[var(--el-color-danger-light-9)] px-4 py-6 text-center"
          >
            <div class="text-sm text-[var(--el-color-danger)]">{{ previewError }}</div>
            <el-button size="small" :icon="Refresh" @click="loadPreview">
              {{ t("common.retry") }}
            </el-button>
          </div>

          <div
            v-else-if="previewKind === 'image' && previewObjectUrl"
            class="checkerboard-bg flex min-h-[220px] max-h-[380px] items-center justify-center overflow-hidden rounded border border-[var(--el-border-color-lighter)] p-3"
          >
            <el-image
              :src="previewObjectUrl"
              :preview-src-list="[previewObjectUrl]"
              preview-teleported
              fit="contain"
              class="max-h-[350px] max-w-full"
              @load="handleImageLoad"
            />
          </div>

          <div
            v-else-if="previewKind === 'audio' && previewObjectUrl"
            class="rounded border border-[var(--el-border-color-lighter)] bg-[var(--el-fill-color-lighter)] p-4"
          >
            <audio :src="previewObjectUrl" controls class="w-full" />
          </div>

          <div v-else-if="previewKind === 'text'" class="flex flex-col gap-2">
            <div class="flex items-center justify-between gap-2">
              <span v-if="previewTruncated" class="text-xs text-[var(--el-color-warning)]">
                {{ t("assets.preview.textTruncated", { size: formatBytes(MAX_TEXT_PREVIEW_BYTES) }) }}
              </span>
              <span v-else />
              <el-button link size="small" :icon="CopyDocument" @click="copyPreviewText">
                {{ t("assets.preview.copyText") }}
              </el-button>
            </div>
            <pre
              class="m-0 max-h-[360px] overflow-auto rounded border border-[var(--el-border-color-lighter)] bg-[var(--el-fill-color-lighter)] p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap break-all text-[var(--el-text-color-primary)]"
              v-text="previewText"
            />
          </div>

          <div
            v-else-if="previewKind === 'binary'"
            class="flex flex-col items-center gap-3 rounded border border-[var(--el-border-color-lighter)] bg-[var(--el-fill-color-lighter)] px-4 py-6 text-center text-sm text-[var(--el-text-color-secondary)]"
          >
            <div>{{ t("assets.preview.binaryFallback") }}</div>
            <el-button
              size="small"
              :icon="Link"
              tag="a"
              :href="previewRawUrl"
              target="_blank"
              rel="noopener noreferrer"
            >
              {{ t("assets.preview.openRaw") }}
            </el-button>
          </div>
        </div>

        <div class="flex flex-col gap-2">
          <span class="text-sm font-medium text-[var(--el-text-color-primary)]">
            {{ t("assets.detail.infoSection") }}
          </span>
          <el-descriptions :column="1" size="small" border>
            <el-descriptions-item :label="t('assets.detail.fields.type')">
              <el-tag size="small" effect="plain">
                {{ t(`assets.types.${activeAsset.asset_type}`) }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item :label="t('assets.detail.fields.displayPath')">
              <code class="break-all text-xs">{{ activeAsset.display_path }}</code>
            </el-descriptions-item>
            <el-descriptions-item :label="t('assets.detail.fields.sourceVpath')">
              <code class="break-all text-xs">{{ activeAsset.source_vpath }}</code>
            </el-descriptions-item>
            <el-descriptions-item :label="t('assets.detail.fields.assetKey')">
              <code class="break-all text-xs">{{ activeAsset.asset_key }}</code>
            </el-descriptions-item>
            <el-descriptions-item v-if="activeAsset.preview_mime" :label="t('assets.detail.fields.previewMime')">
              <code class="text-xs">{{ activeAsset.preview_mime }}</code>
            </el-descriptions-item>
          </el-descriptions>
        </div>

        <div v-if="formattedMetadata" class="flex flex-col gap-2">
          <span class="text-sm font-medium text-[var(--el-text-color-primary)]">
            {{ t("assets.detail.metadataSection") }}
          </span>
          <pre
            class="m-0 max-h-[200px] overflow-auto rounded border border-[var(--el-border-color-lighter)] bg-[var(--el-fill-color-lighter)] p-3 font-mono text-xs leading-relaxed text-[var(--el-text-color-primary)]"
            v-text="formattedMetadata"
          />
        </div>

        <div class="flex flex-col gap-2">
          <div class="flex items-center gap-2">
            <span class="text-sm font-medium text-[var(--el-text-color-primary)]">
              {{ t("assets.detail.membersSection") }}
            </span>
            <el-tag size="small" type="info" effect="plain">
              {{ activeAsset.members?.length ?? 0 }}
            </el-tag>
          </div>

          <el-table
            v-if="activeAsset.members && activeAsset.members.length > 0"
            :data="activeAsset.members"
            size="small"
            border
          >
            <el-table-column prop="role" :label="t('assets.detail.memberColumns.role')" width="90" />
            <el-table-column prop="object.class_name" :label="t('assets.detail.memberColumns.className')" width="110" />
            <el-table-column
              prop="object.name"
              :label="t('assets.detail.memberColumns.name')"
              min-width="120"
              show-overflow-tooltip
            />
            <el-table-column :label="t('assets.detail.memberColumns.pathId')" width="110" show-overflow-tooltip>
              <template #default="{ row }">
                <code class="text-xs">{{ row.object.path_id }}</code>
              </template>
            </el-table-column>
            <el-table-column :label="t('assets.detail.memberColumns.size')" width="85" align="right">
              <template #default="{ row }">
                {{ formatBytes(row.object.byte_size) }}
              </template>
            </el-table-column>
            <el-table-column :label="t('assets.detail.memberColumns.actions')" width="72" align="center" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="emit('inspectObject', row.object.id)">
                  {{ t("assets.detail.memberInspect") }}
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </div>
    </div>
  </div>
</template>
