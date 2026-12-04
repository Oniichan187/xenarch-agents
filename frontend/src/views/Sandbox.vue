<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { api, errMsg } from '../api'

const ready = ref<any>(null)
const st = ref<any>(null)
const error = ref('')
const vm = reactive({ name: 'xenarch-agent-1', zone: 'agent', profile: 'medium', base_vhdx: '', linux: true })
const confirmName = ref<Record<string, string>>({})

async function load() {
  try {
    ;[ready.value, st.value] = await Promise.all([api('/sandbox/readiness'), api('/sandbox/status')])
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function create() {
  error.value = ''
  try {
    await api('/sandbox/vms', { body: vm })
    load()
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function op(name: string, opName: string, extra: any = {}) {
  error.value = ''
  try {
    await api(`/sandbox/vms/${name}`, { body: { op: opName, ...extra } })
    load()
  } catch (e) {
    error.value = errMsg(e)
  }
}
onMounted(load)
</script>

<template>
  <h1>Sandbox Manager (Hyper-V)</h1>
  <div v-if="error" class="alert bad">{{ error }}</div>
  <div v-if="ready" class="card">
    <h2>Host readiness</h2>
    <div v-for="c in ready.checks" :key="c.name" class="row" style="margin-bottom: 3px">
      <span class="badge" :class="c.ok ? 'ok' : c.severity === 'info' || c.severity === 'warning' ? 'warn' : 'bad'">{{ c.ok ? 'ok' : c.severity ?? 'fail' }}</span>
      <b>{{ c.name }}</b> <span class="muted">{{ c.detail }}</span>
    </div>
    <div v-if="!ready.isolation_possible" class="alert bad" style="margin-top: 8px">VM isolation is not available. Guest runtimes
      and runtime labs stay disabled; static analysis remains available. Xenarch never falls back to running samples on the host.</div>
  </div>
  <div v-if="st" class="card">
    <h2>Networks</h2>
    <div v-for="s in st.switches" :key="s.name" class="row"><span class="badge ok">{{ s.type }}</span>{{ s.name }}</div>
    <p v-if="!st.switches?.length" class="muted">No Xenarch switches. Run <span class="mono">scripts\setup-hyperv-network.ps1</span> as Administrator.</p>
    <p v-if="st.error" class="alert warn">{{ st.error }}</p>
  </div>
  <div class="card">
    <h2>Create VM from golden image</h2>
    <div class="form">
      <label class="f">Name<input v-model="vm.name" /></label>
      <label class="f">Trust zone<select v-model="vm.zone"><option value="agent">agent (Internal switch, proxy only)</option><option value="lab">lab (Private switch, offline)</option></select></label>
      <label class="f">Resource profile<select v-model="vm.profile"><option v-for="(p, k) in st?.profiles" :key="k" :value="k">{{ k }} ({{ p.cpus }} vCPU, {{ p.memory_mb / 1024 }}–{{ p.max_memory_mb / 1024 }} GB)</option></select></label>
      <label class="f">Golden image<select v-model="vm.base_vhdx"><option v-for="i in st?.images" :key="i" :value="i">{{ i }}</option></select></label>
      <label class="f"><span><input v-model="vm.linux" type="checkbox" /> Linux guest (UEFI CA secure boot)</span></label>
      <button class="primary" :disabled="!vm.base_vhdx" @click="create">Create (differencing disk)</button>
    </div>
    <p class="muted">No shared folders, clipboard, USB or enhanced-session redirection. Files enter labs only via a temporary
      Copy-VMFile channel; exports go to a quarantine folder after your approval.</p>
  </div>
  <div class="card">
    <h2>VMs</h2>
    <table v-if="st?.vms?.length">
      <thead><tr><th>Name</th><th>State</th><th>CPU</th><th>RAM</th><th>Uptime</th><th>Network</th><th>Checkpoints</th><th>Actions</th></tr></thead>
      <tbody><tr v-for="v in st.vms" :key="v.name">
        <td>{{ v.name }}</td><td>{{ v.state }}</td><td>{{ v.cpu_usage }}% / {{ v.cpus }}</td><td>{{ v.memory_assigned_mb }} MB</td>
        <td>{{ Math.round(v.uptime_s / 60) }} min</td><td>{{ v.switches.join(', ') }} {{ v.ips.join(', ') }}</td>
        <td>{{ v.checkpoints.join(', ') || '—' }}</td>
        <td class="row">
          <button @click="op(v.name, 'start')">Start</button><button @click="op(v.name, 'stop')">Stop</button>
          <button @click="op(v.name, 'checkpoint', { checkpoint: 'clean' })">Checkpoint "clean"</button>
          <button @click="op(v.name, 'restore', { checkpoint: 'clean' })">Reset to "clean"</button>
          <input v-model="confirmName[v.name]" placeholder="type name to delete" style="width: 140px" />
          <button class="danger" @click="op(v.name, 'remove', { confirm_text: confirmName[v.name], delete_disks: true })">Delete</button>
        </td></tr></tbody>
    </table>
    <p v-else class="muted">No Xenarch VMs.</p>
  </div>
</template>
