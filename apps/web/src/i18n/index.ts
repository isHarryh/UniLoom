import en from "element-plus/es/locale/lang/en";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import { createI18n } from "vue-i18n";
import { safeGetStorage } from "@/utils/storage";
import enUS from "./locales/en-US";
import zhCN from "./locales/zh-CN";

export type AppLocale = "zh-CN" | "en-US";

export const LOCALE_STORAGE_KEY = "uniloom.locale";

export const ELEMENT_PLUS_LOCALES = {
  "zh-CN": zhCn,
  "en-US": en,
} as const;

function detectInitialLocale(): AppLocale {
  const saved = safeGetStorage(LOCALE_STORAGE_KEY);
  if (saved === "zh-CN" || saved === "en-US") {
    return saved;
  }
  return navigator.language.toLowerCase().startsWith("zh") ? "zh-CN" : "en-US";
}

export const i18n = createI18n({
  legacy: false,
  locale: detectInitialLocale(),
  fallbackLocale: "en-US",
  messages: {
    "zh-CN": zhCN,
    "en-US": enUS,
  },
});
