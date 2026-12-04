<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { api, errMsg, fmtNum, fmtUsd } from '../api'
import ActionDialog from '../components/ActionDialog.vue'

const f = reactive<any>({
  gpu_name: '', num_gpus_min: null, gpu_ram_gb_min: null, total_vram_gb_min: null, max_dph: null,
  max_dph_per_gb_vram: null, cpu_cores_min: null, cpu_ram_gb_min: null, disk_gb_min: null, inet_down_min: null,
  pcie_bw_min: null, cuda_min: null, reliability_min: 0.95, country: '', rent_type: 'on-demand', verified_only: true,
  storage_gb: 40, order: 'dph_total', limit: 64,
})
const offers = ref<any[]>([])
const fetchedAt = ref<number | null>(null)
const busy = ref(false)
const error = ref('')
const sortKey = ref('dph_total')
const rent = reactive({ image: 'pytorch/pytorch', disk_gb: 40, label: 'xenarch', project_id: '', expected_hours: null })
const action = ref<any>(null)
const result = ref('')
const providers = ref<any[]>([])
api('/providers').then((p) => (providers.value = p)).catch(() => {})

async function search() {
  busy.value = true
  error.value = ''
  try {
    const body: any = {}
    for (const [k, v] of Object.entries(f)) if (v !== null && v !== '') body[k] = v
    const r = await api('/vast/offers', { body })
    offers.value = r.offers
    fetchedAt.value = r.fetched_at
  } catch (e) {
    error.value = errMsg(e)
  } finally {
    busy.value = false
  }
}
const sorted = computed(() =>
  [...offers.value].sort((a, b) => (a[sortKey.value] ?? Infinity) - (b[sortKey.value] ?? Infinity)),
)
async function prepare(o: any) {
  error.value = ''
  try {
    action.value = await api('/actions/prepare', {
      body: { kind: 'rent', offer_id: o.offer_id, rent_type: o.rent_type, image: rent.image, disk_gb: rent.disk_gb,
        label: rent.label, project_id: rent.project_id || null, expected_hours: rent.expected_hours },
    })
  } catch (e) {
    error.value = errMsg(e)
  }
}
function done(r: any) {
  action.value = null
  result.value = `Rented: instance ${r.instance_id}. Track it under Instances.`
}
</script>

<template>
  <h1>GPU Marketplace</h1>
  <div class="card">
    <div class="row" style="margin-bottom: 8px">
      <span v-for="p in providers" :key="p.name" class="badge" :class="p.status === 'implemented' ? 'ok' : ''" :title="p.notes">
        {{ p.label }}: {{ p.status }}</span>
    </div>
    <div class="form">
      <label class="f">GPU model<input v-model="f.gpu_name" placeholder="RTX 3090" /></label>
      <label class="f">Min GPUs<input v-model.number="f.num_gpus_min" type="number" /></label>
      <label class="f">Min VRAM / GPU (GB)<input v-model.number="f.gpu_ram_gb_min" type="number" /></label>
      <label class="f">Min total VRAM (GB)<input v-model.number="f.total_vram_gb_min" type="number" /></label>
      <label class="f">Max $/h<input v-model.number="f.max_dph" type="number" step="0.01" /></label>
      <label class="f">Max $/h per GB VRAM<input v-model.number="f.max_dph_per_gb_vram" type="number" step="0.001" /></label>
      <label class="f">Min CPU cores<input v-model.number="f.cpu_cores_min" type="number" /></label>
      <label class="f">Min RAM (GB)<input v-model.number="f.cpu_ram_gb_min" type="number" /></label>
      <label class="f">Min disk (GB)<input v-model.number="f.disk_gb_min" type="number" /></label>
      <label class="f">Min download (Mbit/s)<input v-model.number="f.inet_down_min" type="number" /></label>
      <label class="f">Min PCIe BW (GB/s)<input v-model.number="f.pcie_bw_min" type="number" /></label>
      <label class="f">Min CUDA<input v-model.number="f.cuda_min" type="number" step="0.1" /></label>
      <label class="f">Min reliability<input v-model.number="f.reliability_min" type="number" step="0.01" /></label>
      <label class="f">Country (ISO)<input v-model="f.country" placeholder="DE" /></label>
      <label class="f">Rent type<select v-model="f.rent_type"><option>on-demand</option><option value="bid">interruptible (bid)</option><option>reserved</option></select></label>
      <label class="f">Storage for price (GB)<input v-model.number="f.storage_gb" type="number" /></label>
      <label class="f"><span><input v-model="f.verified_only" type="checkbox" /> verified hosts only</span></label>
      <button class="primary" :disabled="busy" @click="search">{{ busy ? 'Searching…' : 'Search offers' }}</button>
    </div>
  </div>
  <div v-if="error" class="alert bad">{{ error }}</div>
  <div v-if="result" class="alert info">{{ result }}</div>
  <div class="card">
    <h2>Rental settings</h2>
    <div class="form">
      <label class="f">Docker image<input v-model="rent.image" /></label>
      <label class="f">Disk (GB)<input v-model.number="rent.disk_gb" type="number" /></label>
      <label class="f">Label<input v-model="rent.label" /></label>
      <label class="f">Project ID (budget scope)<input v-model="rent.project_id" /></label>
      <label class="f">Expected hours (budget check)<input v-model.number="rent.expected_hours" type="number" /></label>
    </div>
    <p class="muted">Use the Models page for automated model deployment. Renting always requires PIN confirmation.</p>
  </div>
  <div class="card">
    <div class="row" style="justify-content: space-between">
      <h2>{{ offers.length }} offers</h2>
      <label class="row label">Sort by <select v-model="sortKey">
        <option value="dph_total">$/h</option><option value="dph_per_gb_vram">$/h per GB</option>
        <option value="reliability">reliability</option></select></label>
    </div>
    <div class="scroll">
      <table>
        <thead><tr><th>GPU</th><th>VRAM</th><th>$/h</th><th>$/GB·h</th><th>CPU</th><th>RAM</th><th>Disk</th><th>Net ↓/↑</th><th>PCIe</th><th>CUDA</th><th>Rel.</th><th>Loc</th><th>Extra costs</th><th></th></tr></thead>
        <tbody>
          <tr v-for="o in sorted" :key="o.offer_id">
            <td>{{ o.num_gpus }}× {{ o.gpu_name }}</td>
            <td>{{ o.gpu_ram_gb }} / {{ o.total_vram_gb }} GB</td>
            <td>{{ fmtUsd(o.dph_total) }}</td>
            <td>{{ o.dph_per_gb_vram?.toFixed(4) ?? '—' }}</td>
            <td>{{ fmtNum(o.cpu_cores, 0) }}</td>
            <td>{{ fmtNum(o.cpu_ram_gb, 0, ' GB') }}</td>
            <td>{{ fmtNum(o.disk_gb, 0, ' GB') }}</td>
            <td>{{ fmtNum(o.inet_down_mbps, 0) }}/{{ fmtNum(o.inet_up_mbps, 0) }}</td>
            <td>{{ fmtNum(o.pcie_bw_gbps, 1) }}</td>
            <td>{{ fmtNum(o.cuda_max, 1) }}</td>
            <td>{{ fmtNum(o.reliability ? o.reliability * 100 : null, 1, '%') }}</td>
            <td>{{ o.location ?? '?' }}</td>
            <td class="label">storage {{ o.storage_cost_per_gb_month ?? '?' }} $/GB·mo; net {{ o.inet_down_cost_per_gb ?? '?' }}/{{ o.inet_up_cost_per_gb ?? '?' }} $/GB</td>
            <td><button @click="prepare(o)">Rent…</button></td>
          </tr>
        </tbody>
      </table>
    </div>
    <p class="muted">Quotes fetched {{ fetchedAt ? new Date(fetchedAt * 1000).toLocaleTimeString() : '—' }}; offers may expire before rental.</p>
  </div>
  <ActionDialog v-if="action" :action="action" @close="action = null" @done="done" />
</template>
