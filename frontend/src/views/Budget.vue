<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { api, errMsg, fmtNum, fmtUsd } from '../api'

const b = ref<any>(null)
const error = ref('')
const ok = ref('')
const pol = reactive<any>({ scope: 'global', scope_id: '', work_budget_usd: null, max_hourly_usd: null,
  max_runtime_hours: null, min_provider_balance_usd: null, auto_stop_authorized: false, pin: '' })

async function load() {
  try {
    b.value = await api('/budget')
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function save() {
  error.value = ''
  ok.value = ''
  try {
    await api('/budget/policy', { method: 'PUT', body: { ...pol, scope_id: pol.scope === 'global' ? null : pol.scope_id } })
    pol.pin = ''
    ok.value = 'Policy saved.'
    load()
  } catch (e) {
    error.value = errMsg(e)
  }
}
onMounted(load)
</script>

<template>
  <h1>Budget</h1>
  <div class="alert warn">Local limits are best effort: provider billing is delayed, Xenarch may be offline, and stopped
    instances keep accruing storage fees. They are not a provider-side spending cap.</div>
  <div v-if="error" class="alert bad">{{ error }}</div>
  <div v-if="ok" class="alert info">{{ ok }}</div>
  <template v-if="b">
    <div class="grid">
      <div class="card"><div class="label">Running cost</div><div class="kpi">{{ fmtUsd(b.running_cost_per_hour_usd) }}/h</div></div>
      <div class="card"><div class="label">Spent total (estimated)</div><div class="kpi">{{ fmtUsd(b.spent_total_usd_estimated, 2) }}</div></div>
      <div class="card"><div class="label">Work budget remaining</div><div class="kpi">{{ fmtUsd(b.work_budget_remaining_usd, 2) }}</div></div>
      <div class="card"><div class="label">Remaining runtime at current rate</div><div class="kpi">{{ fmtNum(b.remaining_runtime_hours, 1, ' h') }}</div></div>
    </div>
    <div class="card">
      <h2>Policies</h2>
      <table v-if="b.policies.length"><thead><tr><th>Scope</th><th>Work budget</th><th>Max $/h</th><th>Max runtime</th><th>Min balance</th><th>Auto-stop</th></tr></thead>
        <tbody><tr v-for="p in b.policies" :key="p.id"><td>{{ p.scope }}{{ p.scope_id ? ':' + p.scope_id : '' }}</td>
          <td>{{ fmtUsd(p.work_budget_usd, 2) }}</td><td>{{ fmtUsd(p.max_hourly_usd) }}</td><td>{{ fmtNum(p.max_runtime_hours, 1, ' h') }}</td>
          <td>{{ fmtUsd(p.min_provider_balance_usd, 2) }}</td><td>{{ p.auto_stop_authorized ? 'authorized' : 'off' }}</td></tr></tbody></table>
      <p v-else class="muted">No policies. Without a global policy, every rental still needs PIN confirmation.</p>
      <div class="form" style="margin-top: 10px">
        <label class="f">Scope<select v-model="pol.scope"><option>global</option><option>project</option><option>instance</option></select></label>
        <label v-if="pol.scope !== 'global'" class="f">Scope ID<input v-model="pol.scope_id" /></label>
        <label class="f">Work budget ($)<input v-model.number="pol.work_budget_usd" type="number" step="0.5" /></label>
        <label class="f">Max $/h (all running)<input v-model.number="pol.max_hourly_usd" type="number" step="0.05" /></label>
        <label class="f">Max runtime (h)<input v-model.number="pol.max_runtime_hours" type="number" /></label>
        <label class="f">Min provider balance ($)<input v-model.number="pol.min_provider_balance_usd" type="number" /></label>
        <label class="f"><span><input v-model="pol.auto_stop_authorized" type="checkbox" /> authorize automatic STOP (never delete)</span></label>
        <label class="f">PIN<input v-model="pol.pin" type="password" /></label>
        <button class="primary" @click="save">Save policy</button>
      </div>
    </div>
    <div class="card"><h2>Alerts (50 / 75 / 90 / 100 %)</h2>
      <div v-for="a in b.alerts" :key="a.id" class="label">{{ new Date(a.ts * 1000).toLocaleString() }} — {{ a.message }}</div>
      <p v-if="!b.alerts.length" class="muted">None.</p></div>
    <div class="card"><h2>Cost history</h2>
      <table v-if="b.history.length"><thead><tr><th>Day</th><th>Kind</th><th>USD</th><th>Source</th></tr></thead>
        <tbody><tr v-for="(h, i) in b.history" :key="i"><td>{{ h.day }}</td><td>{{ h.kind }}</td><td>{{ fmtUsd(h.usd, 4) }}</td><td>{{ h.all_estimated ? 'estimated' : 'provider' }}</td></tr></tbody></table>
      <p v-else class="muted">No cost events yet.</p>
      <p class="muted">{{ b.disclaimer }}</p></div>
  </template>
</template>
