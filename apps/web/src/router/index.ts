import { createRouter, createWebHistory } from "vue-router";
import WorkbenchLayout from "@/layouts/WorkbenchLayout.vue";
import WorkspaceOverviewView from "@/views/WorkspaceOverviewView.vue";
import WorkspacesView from "@/views/WorkspacesView.vue";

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
      ],
    },
    {
      path: "/:pathMatch(.*)*",
      redirect: { name: "workspaces" },
    },
  ],
});
