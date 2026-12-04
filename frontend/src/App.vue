<script setup lang="ts">
import { ref } from 'vue'
import { hasToken, setToken } from './api'

const authed = ref(hasToken())
const tokenInput = ref('')
function login() {
  setToken(tokenInput.value)
  authed.value = true
}
const nav = [
  ['/', 'Dashboard'],
  ['/marketplace', 'GPU Marketplace'],
  ['/instances', 'Instances'],
  ['/models', 'Models'],
  ['/agents', 'Agents'],
  ['/terminals', 'Terminal Workspace'],
  ['/budget', 'Budget'],
  ['/mcp', 'MCP Manager'],
  ['/re', 'Reverse Engineering'],
  ['/sandbox', 'Sandbox Manager'],
  ['/settings', 'Settings'],
  ['/diagnostics', 'Diagnostics'],
]
</script>

<template>
  <div v-if="!authed" class="modal-bg">
    <div class="modal">
      <div class="brand">Xenarch</div>
      <p class="muted">Open Xenarch with <span class="mono">start.ps1</span>, or paste the management token
        (<span class="mono">xenarch ui-url</span>).</p>
      <div class="row">
        <input v-model="tokenInput" type="password" placeholder="xnm_…" style="flex: 1" @keyup.enter="login" />
        <button class="primary" @click="login">Open</button>
      </div>
    </div>
  </div>
  <div v-else class="layout">
    <aside class="sidebar">
      <div class="brand">Xenarch</div>
      <div class="tagline">Orchestrate agents. Command remote compute.</div>
      <nav class="nav">
        <router-link v-for="[to, label] in nav" :key="to" :to="to">{{ label }}</router-link>
      </nav>
    </aside>
    <main><router-view /></main>
  </div>
</template>
