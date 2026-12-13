<script setup lang="ts">
import { storeToRefs } from "pinia";
import { usePreferencesStore } from "@/stores/preferences";

const preferences = usePreferencesStore();
const { elLocale } = storeToRefs(preferences);
</script>

<template>
  <el-config-provider :locale="elLocale">
    <router-view />
  </el-config-provider>
</template>
