<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, errMsg } from '../api'

const agents = ref<any[]>([])
const selected = ref<string[]>([])
const msg = ref('')
const error = ref('')
const status = ref<any>(null)

onMounted(async () => {
  try {
    agents.value = await api('/agents')
    status.value = await api('/status')
  } catch (e) {
    error.value = errMsg(e)
  }
})

// Mirrors xenarch/agents/terminal.py chunk_layout.
const tabs = computed(() => {
  const n = selected.value.length
  if (n === 0) return []
  if (n <= 5) return [n]
  const out: number[] = []
  let c = n
  while (c > 0) {
    out.push(Math.min(4, c))
    c -= out[out.length - 1]
  }
  return out
})
const describe = (k: number) =>
  ({ 1: 'full window', 2: 'two equal columns', 3: 'one large + two stacked', 4: '2×2 grid', 5: '2×2 grid, last cell split' } as Record<number, string>)[k]

async function launch() {
  error.value = ''
  try {
    const r = await api('/agents/launch', { body: { agent_ids: selected.value } })
    msg.value = `Queued ${r.queued} session(s).` + (r.launcher_online ? '' : ' Launcher offline — run start.ps1.')
  } catch (e) {
    error.value = errMsg(e)
  }
}
</script>

<template>
  <h1>Terminal Workspace</h1>
  <div class="alert info">Sessions run the original Qwen Code CLI in Windows Terminal panes (full TUI, colors, slash commands, MCP).
    Xenarch only prepares the layout and the environment; it does not emulate the CLI.</div>
  <div v-if="status && !status.launcher_online" class="alert warn">Launcher offline: start Xenarch with <span class="mono">start.ps1</span>.</div>
  <div v-if="error" class="alert bad">{{ error }}</div>
  <div v-if="msg" class="alert info">{{ msg }}</div>
  <div class="card">
    <h2>Select agents</h2>
    <div v-for="a in agents" :key="a.id" class="row"><label class="row"><input v-model="selected" type="checkbox" :value="a.id" />
      <b>{{ a.name }}</b> <span class="muted">{{ a.role }} · {{ a.runtime }}</span>
      <span class="badge" :class="a.status === 'running' ? 'ok' : ''">{{ a.status }}</span></label></div>
    <p v-if="!agents.length" class="muted">Create agents first.</p>
  </div>
  <div class="card">
    <h2>Layout preview</h2>
    <div v-for="(k, i) in tabs" :key="i" class="row" style="margin-bottom: 6px">
      <span class="badge">Tab {{ i + 1 }}</span> {{ k }} pane(s): {{ describe(k) }}
    </div>
    <p class="muted">Limitation: Windows Terminal cannot re-layout an already open window from outside; additional agents open
      in a new tab of the "xenarch" window.</p>
    <button class="primary" :disabled="!selected.length" @click="launch">Open {{ selected.length }} session(s)</button>
  </div>
</template>
