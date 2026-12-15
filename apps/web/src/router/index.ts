import { createRouter, createWebHistory } from "vue-router";
import WorkbenchLayout from "@/layouts/WorkbenchLayout.vue";
import WorkspaceAssetsView from "@/views/WorkspaceAssetsView.vue";
import WorkspaceFilesView from "@/views/WorkspaceFilesView.vue";
import WorkspaceInspectorView from "@/views/WorkspaceInspectorView.vue";
import WorkspaceOverviewView from "@/views/WorkspaceOverviewView.vue";
import WorkspacesView from "@/views/WorkspacesView.vue";

declare module "vue-router" {
  interface RouteMeta {
    denseWorkbench?: boolean;
  }
}

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: "/",
      component: WorkbenchLayout,
      children: [
        {
          path: "",
          name: "workspaces",
          component: WorkspacesView,
        },
        {
          path: "workspaces/:workspaceId",
          name: "workspace-overview",
          component: WorkspaceOverviewView,
          props: true,
        },
        {
          path: "workspaces/:workspaceId/files",
          name: "workspace-files",
          component: WorkspaceFilesView,
          props: true,
          meta: { denseWorkbench: true },
        },
        {
          path: "workspaces/:workspaceId/assets",
          name: "workspace-assets",
          component: WorkspaceAssetsView,
          props: true,
          meta: { denseWorkbench: true },
        },
        {
          path: "workspaces/:workspaceId/inspector",
          name: "workspace-inspector",
          component: WorkspaceInspectorView,
          props: true,
          meta: { denseWorkbench: true },
        },
      ],
    },
    {
      path: "/:pathMatch(.*)*",
      redirect: { name: "workspaces" },
    },
  ],
});
