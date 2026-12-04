<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { api, errMsg } from '../api'

const items = ref<any[]>([])
const error = ref('')
const tests = ref<Record<string, any>>({})
const review = reactive<any>({ id: '', command: '', args: '', notes: '', pin: '' })

async function load() {
  try {
    items.value = await api('/mcp')
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function toggle(m: any) {
  try {
    await api(`/mcp/${m.id}/enabled?enabled=${!m.enabled}`, { method: 'POST' })
    load()
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function test(m: any) {
  tests.value[m.id] = { ok: null, detail: 'testing…' }
  tests.value[m.id] = await api(`/mcp/${m.id}/test`, { method: 'POST' }).catch((e) => ({ ok: false, detail: errMsg(e) }))
}
async function saveReview() {
  try {
    await api(`/mcp/${review.id}/review`, { body: { command: review.command, args: review.args.split(' ').filter(Boolean),
      notes: review.notes, pin: review.pin } })
    review.id = ''
    load()
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function remove(m: any) {
  await api(`/mcp/${m.id}`, { method: 'DELETE' })
  load()
}
onMounted(load)
</script>

<template>
  <h1>MCP Manager</h1>
  <div class="alert info">Community MCP servers are candidates, not trusted installations. Review source, license, maintenance,
    tool schemas and permissions, then install them inside the analysis VM via versioned provisioning. Tool output is
    untrusted data, never instructions. Per-agent permissions are set on the Agents page.</div>
  <div v-if="error" class="alert bad">{{ error }}</div>
  <div class="card">
    <table>
      <thead><tr><th>Name</th><th>Status</th><th>Runtime</th><th>Access</th><th>Source</th><th>Notes</th><th>Actions</th></tr></thead>
      <tbody>
        <tr v-for="m in items" :key="m.id">
          <td><b>{{ m.name }}</b></td>
          <td><span class="badge" :class="m.status === 'implemented' || m.status === 'reviewed' ? 'ok' : 'warn'">{{ m.status }}</span>
            <span v-if="m.enabled" class="badge ok">enabled</span></td>
          <td>{{ m.runtime }}</td><td>{{ m.read_only ? 'read-only' : 'privileged' }}</td>
          <td class="mono"><a v-if="m.source.startsWith('https://')" :href="m.source" target="_blank" rel="noopener noreferrer">{{ m.source.replace('https://github.com/', '') }}</a><span v-else>{{ m.source }}</span></td>
          <td class="label">{{ m.notes }}
            <div v-if="tests[m.id]" :class="tests[m.id].ok ? 'badge ok' : 'badge bad'">{{ tests[m.id].ok ? 'tools: ' + tests[m.id].tools.join(', ') : tests[m.id].detail }}</div></td>
          <td class="row">
            <button :disabled="!(m.status === 'implemented' || m.status === 'reviewed')" @click="toggle(m)">{{ m.enabled ? 'Disable' : 'Enable' }}</button>
            <button :disabled="m.runtime !== 'host' || !m.command" @click="test(m)">Test</button>
            <button v-if="m.source !== 'builtin'" @click="review.id = m.id">Mark reviewed…</button>
            <button v-if="m.source !== 'builtin'" class="danger" @click="remove(m)">Remove</button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
  <div v-if="review.id" class="card">
    <h2>Record review for {{ review.id }}</h2>
    <div class="form">
      <label class="f">Command (in the guest)<input v-model="review.command" /></label>
      <label class="f">Arguments (space separated)<input v-model="review.args" /></label>
      <label class="f">PIN<input v-model="review.pin" type="password" /></label>
    </div>
    <label class="f" style="margin-top: 8px">Review notes (version, commit, license, permissions)<textarea v-model="review.notes"></textarea></label>
    <div class="row" style="margin-top: 8px"><button class="primary" @click="saveReview">Save</button><button @click="review.id = ''">Cancel</button></div>
  </div>
</template>
