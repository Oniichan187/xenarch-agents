<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { api, errMsg, fmtAge, fmtNum, fmtUsd } from '../api'

const s = ref<any>(null)
const error = ref('')
let timer: number | undefined

async function load() {
  try {
    s.value = await api('/status')
    error.value = ''
  } catch (e) {
    error.value = errMsg(e)
  }
}
onMounted(() => {
  load()
  timer = window.setInterval(load, 10000)
})
onUnmounted(() => clearInterval(timer))
</script>

<template>
  <h1>Dashboard</h1>
  <div v-if="error" class="alert bad">{{ error }}</div>
  <template v-if="s">
    <div v-if="!s.isolation.isolated" class="alert bad">
      <b>Vault not isolated.</b> {{ s.isolation.explanation }}
      <span v-if="s.isolation.same_user_mode_allowed"> (insecure same-user mode is enabled)</span>
    </div>
    <div v-if="!s.pin_set" class="alert warn">No confirmation PIN set. Paid actions and secret changes are blocked until you set one in <router-link to="/settings">Settings</router-link>.</div>
    <div v-if="s.poll_error" class="alert warn">Provider poll failed: {{ s.poll_error }}</div>

    <div class="grid">
      <div class="card"><div class="label">Vast.ai balance</div>
        <div class="kpi">{{ s.account ? fmtUsd(s.account.balance_usd, 2) : 'unknown' }}</div>
        <div class="label">{{ s.vast_configured ? 'updated ' + fmtAge(s.account?.fetched_at) : 'no management key configured' }}</div></div>
      <div class="card"><div class="label">Running cost (estimate)</div>
        <div class="kpi">{{ fmtUsd(s.budget.running_cost_per_hour_usd) }}/h</div>
        <div class="label">from provider $/h of running instances</div></div>
      <div class="card"><div class="label">Spent last 24 h (estimate)</div>
        <div class="kpi">{{ fmtUsd(s.budget.spent_24h_usd_estimated, 2) }}</div>
        <div class="label">remaining runtime: {{ fmtNum(s.budget.remaining_runtime_hours, 1, ' h') }}</div></div>
      <div class="card"><div class="label">Agents</div>
        <div class="kpi">{{ s.agents.filter((a: any) => a.status === 'running').length }} / {{ s.agents.length }} running</div>
        <div class="label">launcher {{ s.launcher_online ? 'online' : 'offline' }}</div></div>
    </div>

    <div class="card">
      <h2>Instances</h2>
      <table v-if="s.instances.length">
        <thead><tr><th>ID</th><th>Label</th><th>Status</th><th>GPU</th><th>Util</th><th>Temp</th><th>VRAM</th><th>$/h</th><th>Runtime</th><th>Seen</th></tr></thead>
        <tbody>
          <tr v-for="i in s.instances" :key="i.instance_id">
            <td class="mono">{{ i.instance_id }}</td><td>{{ i.label ?? '—' }}</td>
            <td><span class="badge" :class="i.last_status === 'running' ? 'ok' : ''">{{ i.last_status ?? 'unknown' }}</span>
              <span v-if="i.stale" class="badge warn">stale</span></td>
            <td>{{ i.snapshot?.num_gpus ?? '?' }}× {{ i.snapshot?.gpu_name ?? 'unknown' }}</td>
            <td>{{ fmtNum(i.snapshot?.gpu_util, 0, '%') }}</td>
            <td>{{ fmtNum(i.snapshot?.gpu_temp, 0, '°C') }}</td>
            <td>{{ fmtNum(i.snapshot?.vram_gb, 0, ' GB') }}</td>
            <td>{{ fmtUsd(i.last_dph) }}</td>
            <td>{{ fmtNum(i.snapshot?.duration_s ? i.snapshot.duration_s / 3600 : null, 1, ' h') }}</td>
            <td>{{ fmtAge(i.last_seen) }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="muted">No tracked instances. Configure the Vast.ai key in Settings, then import or rent instances.</p>
    </div>

    <div class="grid">
      <div class="card">
        <h2>Inference ({{ s.inference.window }})</h2>
        <table v-if="s.inference.per_model.length">
          <thead><tr><th>Model</th><th>Req</th><th>TTFT</th><th>Tok/s</th><th>Err</th></tr></thead>
          <tbody><tr v-for="m in s.inference.per_model" :key="m.model">
            <td>{{ m.model }}</td><td>{{ m.requests }}</td><td>{{ fmtNum(m.avg_ttft_ms, 0, ' ms') }}</td>
            <td>{{ fmtNum(m.tokens_per_s, 1) }}</td><td>{{ m.errors }}</td></tr></tbody>
        </table>
        <p v-else class="muted">No proxy traffic in the last hour.</p>
        <p class="label">Queue: {{ s.inference.queue }}</p>
      </div>
      <div class="card">
        <h2>Server profiles</h2>
        <div v-for="p in s.profiles" :key="p.id" class="row" style="margin-bottom: 4px">
          <span class="badge" :class="p.enabled ? 'ok' : ''">{{ p.enabled ? 'on' : 'off' }}</span>
          <b>{{ p.name }}</b><span class="muted mono">{{ p.models.join(', ') }}</span>
        </div>
        <p v-if="!s.profiles.length" class="muted">None yet (Settings → Server profiles).</p>
      </div>
      <div class="card">
        <h2>MCP</h2>
        <div v-for="m in s.mcp" :key="m.id" class="row" style="margin-bottom: 4px">
          <span class="badge" :class="m.enabled ? 'ok' : ''">{{ m.enabled ? 'enabled' : 'off' }}</span>{{ m.name }}
          <span class="muted">{{ m.status }}</span>
        </div>
      </div>
    </div>
    <p class="muted">Costs are local estimates; provider invoices are authoritative. Xenarch {{ s.version }}.</p>
  </template>
</template>
