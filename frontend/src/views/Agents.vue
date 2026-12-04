<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api, errMsg } from '../api'

const agents = ref<any[]>([])
const roles = ref<Record<string, any>>({})
const profiles = ref<any[]>([])
const mcps = ref<any[]>([])
const projects = ref<any[]>([])
const error = ref('')
const editing = ref<any>(null)

const blank = () => ({ id: null, name: '', role: 'developer', workdir: '', profile_id: '', model: '', instructions: '',
  context_limit: null, approval_mode: 'default', allowed_mcps: [] as string[], use_worktree: true, project_id: '', runtime: 'host' })

async function load() {
  try {
    ;[agents.value, roles.value, profiles.value, mcps.value, projects.value] = await Promise.all([
      api('/agents'), api('/agents/roles'), api('/profiles'), api('/mcp'), api('/projects')])
  } catch (e) {
    error.value = errMsg(e)
  }
}
function edit(a?: any) {
  editing.value = a ? { ...a, profile_id: a.profile_id ?? '', model: a.model ?? '', project_id: a.project_id ?? '' } : blank()
}
function onRole() {
  const r = roles.value[editing.value.role]
  if (r && !editing.value.id) {
    editing.value.instructions = r.instructions
    editing.value.approval_mode = r.approval_mode
  }
}
async function save() {
  error.value = ''
  const e = editing.value
  const body = { ...e, profile_id: e.profile_id || null, model: e.model || null, project_id: e.project_id || null }
  delete body.id
  try {
    if (e.id) await api(`/agents/${e.id}`, { method: 'PUT', body })
    else await api('/agents', { body })
    editing.value = null
    load()
  } catch (err) {
    error.value = errMsg(err)
  }
}
async function op(path: string, method = 'POST') {
  try {
    await api(path, { method })
    load()
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function launch(ids: string[], resume = false) {
  try {
    const r = await api('/agents/launch', { body: { agent_ids: ids, resume } })
    if (!r.launcher_online) error.value = 'Queued, but the launcher is offline. Start Xenarch with start.ps1.'
    load()
  } catch (e) {
    error.value = errMsg(e)
  }
}
const modelsFor = (pid: string) => profiles.value.find((p) => p.id === pid)?.models ?? []
onMounted(load)
</script>

<template>
  <h1>Agents</h1>
  <div v-if="error" class="alert bad">{{ error }}</div>
  <div class="row" style="margin-bottom: 12px"><button class="primary" @click="edit()">New agent</button></div>

  <div v-if="editing" class="card">
    <h2>{{ editing.id ? 'Edit agent' : 'New agent' }}</h2>
    <div class="form">
      <label class="f">Name<input v-model="editing.name" /></label>
      <label class="f">Role<select v-model="editing.role" @change="onRole"><option v-for="(r, k) in roles" :key="k" :value="k">{{ r.label }}</option></select></label>
      <label class="f">Runtime<select v-model="editing.runtime"><option value="host">host (restricted user process)</option><option value="guest">guest VM (isolated)</option></select></label>
      <label class="f">Working folder (absolute)<input v-model="editing.workdir" placeholder="C:\Projects\app" /></label>
      <label class="f">Server profile<select v-model="editing.profile_id"><option value="">—</option><option v-for="p in profiles" :key="p.id" :value="p.id">{{ p.name }}</option></select></label>
      <label class="f">Model<select v-model="editing.model"><option value="">profile default</option><option v-for="m in modelsFor(editing.profile_id)" :key="m">{{ m }}</option></select></label>
      <label class="f">Approval mode<select v-model="editing.approval_mode"><option>plan</option><option>default</option><option>auto-edit</option><option>auto</option><option :disabled="editing.runtime === 'host'">yolo</option></select></label>
      <label class="f">Context limit (tokens, advisory)<input v-model.number="editing.context_limit" type="number" /></label>
      <label class="f">Project<select v-model="editing.project_id"><option value="">—</option><option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }}</option></select></label>
      <label class="f"><span><input v-model="editing.use_worktree" type="checkbox" /> own git worktree</span></label>
    </div>
    <label class="f" style="margin-top: 10px">Instructions<textarea v-model="editing.instructions"></textarea></label>
    <div class="label" style="margin-top: 8px">Allowed MCP servers</div>
    <div class="row"><label v-for="m in mcps.filter((x) => x.enabled)" :key="m.id" class="row"><input v-model="editing.allowed_mcps" type="checkbox" :value="m.id" />{{ m.name }}</label>
      <span v-if="!mcps.some((x) => x.enabled)" class="muted">none enabled</span></div>
    <div class="row" style="margin-top: 10px"><button class="primary" @click="save">Save</button><button @click="editing = null">Cancel</button></div>
  </div>

  <div class="card">
    <table v-if="agents.length">
      <thead><tr><th>Name</th><th>Role</th><th>Runtime</th><th>Model</th><th>Folder</th><th>Approval</th><th>MCP</th><th>Status</th><th>Actions</th></tr></thead>
      <tbody>
        <tr v-for="a in agents" :key="a.id">
          <td><b>{{ a.name }}</b></td><td>{{ roles[a.role]?.label ?? a.role }}</td><td>{{ a.runtime }}</td>
          <td class="mono">{{ a.model ?? 'default' }}</td><td class="mono">{{ a.workdir }}</td><td>{{ a.approval_mode }}</td>
          <td>{{ a.allowed_mcps.join(', ') || '—' }}</td>
          <td><span class="badge" :class="a.status === 'running' ? 'ok' : a.status === 'launching' ? 'warn' : ''">{{ a.status }}</span></td>
          <td class="row">
            <button @click="launch([a.id])">Start</button>
            <button :disabled="!a.session_id" @click="launch([a.id], true)">Resume</button>
            <button @click="op(`/agents/${a.id}/stop`)">Stop</button>
            <button @click="op(`/agents/${a.id}/stop`).then(() => launch([a.id], true))">Restart</button>
            <button @click="edit(a)">Edit</button>
            <button @click="op(`/agents/${a.id}/duplicate`)">Duplicate</button>
            <button class="danger" @click="op(`/agents/${a.id}`, 'DELETE')">Remove</button>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-else class="muted">No agents yet.</p>
    <p class="muted">Each start issues a fresh, scoped proxy token (old ones are revoked). Agents never receive provider keys.</p>
  </div>
</template>
