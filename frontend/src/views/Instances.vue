<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api, errMsg, fmtNum, fmtUsd } from '../api'
import ActionDialog from '../components/ActionDialog.vue'

const items = ref<any[]>([])
const error = ref('')
const busy = ref(false)
const action = ref<any>(null)
const logs = ref<{ id: string; text: string } | null>(null)

async function load() {
  busy.value = true
  try {
    items.value = (await api('/vast/instances')).instances
    error.value = ''
  } catch (e) {
    error.value = errMsg(e)
  } finally {
    busy.value = false
  }
}
async function act(kind: string, id: string) {
  try {
    action.value = await api('/actions/prepare', { body: { kind, instance_id: id } })
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function importInst(id: string) {
  await api(`/vast/instances/${id}/import`, { method: 'POST' })
  load()
}
async function showLogs(id: string) {
  logs.value = { id, text: 'loading…' }
  try {
    logs.value = { id, text: (await api(`/vast/instances/${id}/logs?tail=300`)).logs || '(empty)' }
  } catch (e) {
    logs.value = { id, text: errMsg(e) }
  }
}
onMounted(load)
</script>

<template>
  <h1>Instances</h1>
  <div class="row" style="margin-bottom: 12px"><button :disabled="busy" @click="load">Refresh from provider</button></div>
  <div v-if="error" class="alert bad">{{ error }}</div>
  <div class="card">
    <table v-if="items.length">
      <thead><tr><th>ID</th><th>Label</th><th>Status</th><th>GPU</th><th>Util</th><th>Temp</th><th>VRAM used</th><th>$/h</th><th>Runtime</th><th>SSH</th><th>Message</th><th>Actions</th></tr></thead>
      <tbody>
        <tr v-for="i in items" :key="i.instance_id">
          <td class="mono">{{ i.instance_id }}</td><td>{{ i.label ?? '—' }}</td>
          <td><span class="badge" :class="i.status === 'running' ? 'ok' : ''">{{ i.status }}</span></td>
          <td>{{ i.num_gpus ?? '?' }}× {{ i.gpu_name ?? '?' }}</td>
          <td>{{ fmtNum(i.gpu_util, 0, '%') }}</td><td>{{ fmtNum(i.gpu_temp, 0, '°C') }}</td>
          <td>{{ fmtNum(i.vram_used_gb, 1) }} / {{ fmtNum(i.vram_gb, 0, ' GB') }}</td>
          <td>{{ fmtUsd(i.dph_total) }}</td>
          <td>{{ fmtNum(i.duration_s ? i.duration_s / 3600 : null, 1, ' h') }}</td>
          <td class="mono">{{ i.ssh_host ? `${i.ssh_host}:${i.ssh_port}` : '—' }}</td>
          <td class="label">{{ i.status_msg ?? '' }}</td>
          <td class="row">
            <button v-if="!i.tracked" @click="importInst(i.instance_id)">Import</button>
            <button v-if="i.status !== 'running'" @click="act('start', i.instance_id)">Start</button>
            <button v-if="i.status === 'running'" @click="act('stop', i.instance_id)">Stop</button>
            <button @click="act('reboot', i.instance_id)">Restart</button>
            <button @click="showLogs(i.instance_id)">Logs</button>
            <button class="danger" @click="act('destroy', i.instance_id)">Delete…</button>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-else class="muted">No instances on the provider account (or key not configured).</p>
    <p class="muted">Stopped instances keep accruing storage fees. Deleting destroys all instance data and needs PIN + typed ID.</p>
  </div>
  <div v-if="logs" class="card"><h2>Logs {{ logs.id }} (sanitized)</h2><pre>{{ logs.text }}</pre></div>
  <ActionDialog v-if="action" :action="action" @close="action = null" @done="action = null; load()" />
</template>
