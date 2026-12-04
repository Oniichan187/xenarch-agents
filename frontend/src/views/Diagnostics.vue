<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api, errMsg } from '../api'

const d = ref<any>(null)
const audit = ref<any[]>([])
const error = ref('')
onMounted(async () => {
  try {
    ;[d.value, audit.value] = await Promise.all([api('/diagnostics'), api('/audit?limit=200')])
  } catch (e) {
    error.value = errMsg(e)
  }
})
</script>

<template>
  <h1>Diagnostics</h1>
  <div v-if="error" class="alert bad">{{ error }}</div>
  <template v-if="d">
    <div class="card">
      <h2>Service</h2>
      <div class="row"><span class="badge" :class="d.isolation.isolated ? 'ok' : 'bad'">vault {{ d.isolation.isolated ? 'isolated' : 'NOT isolated' }}</span>
        <span class="badge">process user {{ d.isolation.process_user }}</span>
        <span class="badge" :class="d.launcher_online ? 'ok' : 'warn'">launcher {{ d.launcher_online ? 'online' : 'offline' }}</span>
        <span class="badge">proxy {{ d.proxy }}</span><span class="badge">guest proxy {{ d.guest_proxy ?? 'off' }}</span></div>
      <p class="label mono">home: {{ d.home }}</p>
    </div>
    <div class="card">
      <h2>Tools (seen by the service process)</h2>
      <table><tbody><tr v-for="(v, k) in d.versions" :key="k"><td>{{ k }}</td>
        <td><span class="badge" :class="v ? 'ok' : ''">{{ v ?? 'not found' }}</span></td></tr></tbody></table>
      <p class="muted">{{ d.note }} Run <span class="mono">doctor.ps1</span> for host-level checks.</p>
    </div>
  </template>
  <div class="card">
    <h2>Audit log</h2>
    <div class="scroll"><table><thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Detail (redacted)</th></tr></thead>
      <tbody><tr v-for="a in audit" :key="a.id"><td>{{ new Date(a.ts * 1000).toLocaleString() }}</td><td>{{ a.actor }}</td>
        <td>{{ a.action }}</td><td class="mono">{{ a.detail }}</td></tr></tbody></table></div>
  </div>
</template>
