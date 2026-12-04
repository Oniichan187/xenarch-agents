import { createApp } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import App from './App.vue'
import { captureToken } from './api'
import './style.css'

captureToken()

const routes = [
  { path: '/', component: () => import('./views/Dashboard.vue'), meta: { title: 'Dashboard' } },
  { path: '/marketplace', component: () => import('./views/Marketplace.vue'), meta: { title: 'GPU Marketplace' } },
  { path: '/instances', component: () => import('./views/Instances.vue'), meta: { title: 'Instances' } },
  { path: '/models', component: () => import('./views/Models.vue'), meta: { title: 'Models' } },
  { path: '/agents', component: () => import('./views/Agents.vue'), meta: { title: 'Agents' } },
  { path: '/terminals', component: () => import('./views/Terminals.vue'), meta: { title: 'Terminal Workspace' } },
  { path: '/budget', component: () => import('./views/Budget.vue'), meta: { title: 'Budget' } },
  { path: '/mcp', component: () => import('./views/Mcp.vue'), meta: { title: 'MCP Manager' } },
  { path: '/re', component: () => import('./views/ReverseEngineering.vue'), meta: { title: 'Reverse Engineering' } },
  { path: '/sandbox', component: () => import('./views/Sandbox.vue'), meta: { title: 'Sandbox Manager' } },
  { path: '/settings', component: () => import('./views/Settings.vue'), meta: { title: 'Settings' } },
  { path: '/diagnostics', component: () => import('./views/Diagnostics.vue'), meta: { title: 'Diagnostics' } },
]

const router = createRouter({ history: createWebHistory(), routes })
router.afterEach((to) => {
  document.title = `Xenarch — ${String(to.meta.title ?? '')}`
})
createApp(App).use(router).mount('#app')
