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
// Vast.ai gpu_name values (exact match). Names seen in search results are added automatically.
const KNOWN_GPUS = ['RTX 3060', 'RTX 3070', 'RTX 3080', 'RTX 3090', 'RTX 4070', 'RTX 4080', 'RTX 4090', 'RTX 5090',
  'RTX A4000', 'RTX A5000', 'RTX A6000', 'RTX 6000Ada', 'L4', 'L40', 'L40S', 'A40', 'A100 PCIE', 'A100 SXM4',
  'H100 PCIE', 'H100 SXM', 'H100 NVL', 'H200', 'Tesla V100']
const seenGpus = ref<string[]>(JSON.parse(localStorage.getItem('xenarch.gpuNames') || '[]'))
const gpuNames = computed(() => [...new Set([...KNOWN_GPUS, ...seenGpus.value])].sort())
const usd = (v: number) => `$${v}`
const numericFilters = [
  { key: 'num_gpus_min', label: 'Min GPUs', values: [1, 2, 4, 8] },
  { key: 'gpu_ram_gb_min', label: 'Min VRAM / GPU', values: [8, 12, 16, 24, 32, 40, 48, 80], fmt: (v: number) => `${v} GB` },
  { key: 'total_vram_gb_min', label: 'Min total VRAM', values: [16, 24, 48, 80, 96, 160, 320, 640], fmt: (v: number) => `${v} GB` },
  { key: 'max_dph', label: 'Max $/h', values: [0.1, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2, 3, 5, 10], fmt: usd },
  { key: 'max_dph_per_gb_vram', label: 'Max $/h per GB VRAM', values: [0.005, 0.01, 0.015, 0.02, 0.03, 0.05], fmt: usd },
  { key: 'cpu_cores_min', label: 'Min CPU cores', values: [4, 8, 16, 32, 64] },
  { key: 'cpu_ram_gb_min', label: 'Min RAM', values: [16, 32, 64, 128, 256], fmt: (v: number) => `${v} GB` },
  { key: 'disk_gb_min', label: 'Min disk', values: [20, 50, 100, 200, 500, 1000], fmt: (v: number) => `${v} GB` },
  { key: 'inet_down_min', label: 'Min download', values: [100, 250, 500, 1000, 2000], fmt: (v: number) => `${v} Mbit/s` },
  { key: 'pcie_bw_min', label: 'Min PCIe BW', values: [3, 6, 12, 24], fmt: (v: number) => `${v} GB/s` },
  { key: 'cuda_min', label: 'Min CUDA', values: [11.8, 12.0, 12.1, 12.4, 12.6, 12.8] },
  { key: 'reliability_min', label: 'Min reliability', values: [0.9, 0.95, 0.98, 0.99], fmt: (v: number) => `${v * 100}%` },
]
const countries = [['DE', 'Germany'], ['NL', 'Netherlands'], ['FR', 'France'], ['GB', 'United Kingdom'], ['SE', 'Sweden'],
  ['NO', 'Norway'], ['FI', 'Finland'], ['PL', 'Poland'], ['CZ', 'Czechia'], ['ES', 'Spain'], ['IT', 'Italy'], ['CH', 'Switzerland'],
  ['US', 'United States'], ['CA', 'Canada'], ['JP', 'Japan'], ['KR', 'South Korea'], ['SG', 'Singapore'], ['AU', 'Australia']]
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
    const names = new Set(seenGpus.value)
    for (const o of r.offers) if (o.gpu_name && o.gpu_name !== 'unknown') names.add(o.gpu_name)
    seenGpus.value = [...names]
    localStorage.setItem('xenarch.gpuNames', JSON.stringify(seenGpus.value))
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
      <label class="f">GPU model<select v-model="f.gpu_name"><option value="">any</option>
        <option v-for="g in gpuNames" :key="g" :value="g">{{ g }}</option></select></label>
      <label v-for="d in numericFilters" :key="d.key" class="f">{{ d.label }}<select v-model="f[d.key]">
        <option :value="null">any</option>
        <option v-for="v in d.values" :key="v" :value="v">{{ d.fmt ? d.fmt(v) : v }}</option></select></label>
      <label class="f">Country<select v-model="f.country"><option value="">any</option>
        <option v-for="c in countries" :key="c[0]" :value="c[0]">{{ c[0] }} – {{ c[1] }}</option></select></label>
      <label class="f">Rent type<select v-model="f.rent_type"><option>on-demand</option><option value="bid">interruptible (bid)</option><option>reserved</option></select></label>
      <label class="f">Storage for price (GB)<select v-model="f.storage_gb"><option v-for="v in [10, 20, 40, 80, 150, 300, 500]" :key="v" :value="v">{{ v }} GB</option></select></label>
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
