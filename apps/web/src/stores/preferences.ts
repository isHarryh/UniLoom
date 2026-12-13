import { defineStore } from "pinia";
import { computed, onScopeDispose, ref } from "vue";
import { type AppLocale, ELEMENT_PLUS_LOCALES, i18n, LOCALE_STORAGE_KEY } from "@/i18n";
import { safeGetStorage, safeSetStorage } from "@/utils/storage";

export type ThemeMode = "system" | "light" | "dark";

export interface RecentWorkspaceItem {
  workspace_dir: string;
  name: string;
}

const THEME_KEY = "uniloom.theme";
const RECENT_KEY = "uniloom.recent_workspaces";
const MAX_RECENT_ITEMS = 10;

function loadThemeMode(): ThemeMode {
  const saved = safeGetStorage(THEME_KEY);
  if (saved === "system" || saved === "light" || saved === "dark") {
    return saved;
  }
  return "system";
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
    recentWorkspaces,
    init,
    setLocale,
    setThemeMode,
    recordRecentWorkspace,
    removeRecentWorkspace,
    clearRecentWorkspaces,
  };
});
