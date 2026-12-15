import { defineStore } from "pinia";
import { computed, onScopeDispose, ref } from "vue";
import { type AppLocale, ELEMENT_PLUS_LOCALES, i18n, LOCALE_STORAGE_KEY } from "@/i18n";
import { safeGetStorage, safeSetStorage } from "@/utils/storage";

export type ThemeMode = "system" | "light" | "dark";
export type SidebarMode = "auto" | "expanded" | "collapsed";

export interface RecentWorkspaceItem {
  workspace_dir: string;
  name: string;
}

export const MIN_ASSET_PREVIEW_WIDTH = 320;

const THEME_KEY = "uniloom.theme";
const SIDEBAR_MODE_KEY = "uniloom.sidebar_mode";
const ASSET_PREVIEW_WIDTH_KEY = "uniloom.asset_preview_width";
const RECENT_KEY = "uniloom.recent_workspaces";
const MAX_RECENT_ITEMS = 10;
const DEFAULT_ASSET_PREVIEW_WIDTH = 420;

function clampAssetPreviewWidth(width: number): number {
  return Math.max(MIN_ASSET_PREVIEW_WIDTH, Math.round(width));
}

function loadThemeMode(): ThemeMode {
  const saved = safeGetStorage(THEME_KEY);
  if (saved === "system" || saved === "light" || saved === "dark") {
    return saved;
  }
  return "system";
}

function loadSidebarMode(): SidebarMode {
  const saved = safeGetStorage(SIDEBAR_MODE_KEY);
  if (saved === "auto" || saved === "expanded" || saved === "collapsed") {
    return saved;
  }
  return "auto";
}

function loadAssetPreviewWidth(): number {
  const saved = safeGetStorage(ASSET_PREVIEW_WIDTH_KEY);
  if (!saved) {
    return DEFAULT_ASSET_PREVIEW_WIDTH;
  }
  const parsed = Number(saved);
  if (!Number.isFinite(parsed)) {
    return DEFAULT_ASSET_PREVIEW_WIDTH;
  }
  return clampAssetPreviewWidth(parsed);
}

function loadRecentWorkspaces(): RecentWorkspaceItem[] {
  const raw = safeGetStorage(RECENT_KEY);
  if (!raw) {
    return [];
  }
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) {
      return [];
    }
    return parsed
      .filter(
        (item): item is RecentWorkspaceItem =>
          typeof item === "object" &&
          item !== null &&
          typeof (item as RecentWorkspaceItem).workspace_dir === "string" &&
          typeof (item as RecentWorkspaceItem).name === "string",
      )
      .map((item) => ({ workspace_dir: item.workspace_dir, name: item.name }));
  } catch {
    return [];
  }
}

export const usePreferencesStore = defineStore("preferences", () => {
  const locale = ref<AppLocale>(i18n.global.locale.value as AppLocale);
  const themeMode = ref<ThemeMode>(loadThemeMode());
  const sidebarMode = ref<SidebarMode>(loadSidebarMode());
  const assetPreviewWidth = ref<number>(loadAssetPreviewWidth());
  const recentWorkspaces = ref<RecentWorkspaceItem[]>(loadRecentWorkspaces());
  const mediaQuery = window.matchMedia("(prefers-color-scheme: dark)");
  const systemPrefersDark = ref<boolean>(mediaQuery.matches);

  const isDark = computed<boolean>(() => {
    if (themeMode.value === "dark") {
      return true;
    }
    if (themeMode.value === "light") {
      return false;
    }
    return systemPrefersDark.value;
  });

  const elLocale = computed(() => ELEMENT_PLUS_LOCALES[locale.value]);

  function applyTheme(): void {
    document.documentElement.classList.toggle("dark", isDark.value);
  }

  function applyLocale(): void {
    i18n.global.locale.value = locale.value;
    document.documentElement.lang = locale.value;
  }

  function setLocale(next: AppLocale): void {
    locale.value = next;
    safeSetStorage(LOCALE_STORAGE_KEY, next);
    applyLocale();
  }

  function setThemeMode(next: ThemeMode): void {
    themeMode.value = next;
    safeSetStorage(THEME_KEY, next);
    applyTheme();
  }

  function setSidebarMode(next: SidebarMode): void {
    sidebarMode.value = next;
    safeSetStorage(SIDEBAR_MODE_KEY, next);
  }

  function setAssetPreviewWidth(width: number): void {
    if (!Number.isFinite(width)) {
      return;
    }
    const clamped = clampAssetPreviewWidth(width);
    assetPreviewWidth.value = clamped;
    safeSetStorage(ASSET_PREVIEW_WIDTH_KEY, String(clamped));
  }

  function persistRecent(): void {
    safeSetStorage(RECENT_KEY, JSON.stringify(recentWorkspaces.value));
  }

  function recordRecentWorkspace(workspaceDir: string, name: string): void {
    const filtered = recentWorkspaces.value.filter((item) => item.workspace_dir !== workspaceDir);
    recentWorkspaces.value = [{ workspace_dir: workspaceDir, name }, ...filtered].slice(0, MAX_RECENT_ITEMS);
    persistRecent();
  }

  function removeRecentWorkspace(workspaceDir: string): void {
    recentWorkspaces.value = recentWorkspaces.value.filter((item) => item.workspace_dir !== workspaceDir);
    persistRecent();
  }

  function clearRecentWorkspaces(): void {
    recentWorkspaces.value = [];
    persistRecent();
  }

  const onMediaChange = (event: MediaQueryListEvent): void => {
    systemPrefersDark.value = event.matches;
    applyTheme();
  };

  let initialized = false;
  function init(): void {
    if (initialized) {
      return;
    }
    initialized = true;
    applyLocale();
    applyTheme();
    mediaQuery.addEventListener("change", onMediaChange);
  }

  onScopeDispose(() => {
    if (initialized) {
      mediaQuery.removeEventListener("change", onMediaChange);
      initialized = false;
    }
  });

  return {
    locale,
    elLocale,
    themeMode,
    sidebarMode,
    assetPreviewWidth,
    recentWorkspaces,
    init,
    setLocale,
    setThemeMode,
    setSidebarMode,
    setAssetPreviewWidth,
    recordRecentWorkspace,
    removeRecentWorkspace,
    clearRecentWorkspaces,
  };
});
