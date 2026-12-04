<script setup lang="ts">
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import { api, errMsg } from '../api'
import ActionDialog from '../components/ActionDialog.vue'

const meta = ref<any>(null)
const repo = ref('Qwen/Qwen3-8B')
const info = ref<any>(null)
const error = ref('')
const est = reactive<any>({ params_b: 27, quant: 'q6_k', context: 65536, parallel: 1, kv_type: 'fp16', num_gpus: 2,
  gpu_ram_gb: 24, backend: 'llama.cpp', layers: null, kv_heads: null, head_dim: null, max_context: null })
const estimate = ref<any>(null)
const dep = reactive<any>({ offer_id: '', model_id: '', served_name: '', backend: 'llama.cpp', context: 32768,
  parallel: 1, disk_gb: 80, tool_call_parser: 'hermes', project_id: '' })
const action = ref<any>(null)
const deployments = ref<any[]>([])
let timer: number | undefined

async function lookup() {
  error.value = ''
  info.value = null
  try {
    info.value = await api(`/models/lookup?repo_id=${encodeURIComponent(repo.value)}`)
    if (info.value.params_b) est.params_b = info.value.params_b
    Object.assign(est, { layers: info.value.shape.layers, kv_heads: info.value.shape.kv_heads,
      head_dim: info.value.shape.head_dim, max_context: info.value.shape.max_context })
    dep.model_id = repo.value
    dep.served_name = repo.value.split('/')[1]?.toLowerCase() ?? repo.value
    dep.backend = info.value.formats.includes('gguf') ? 'llama.cpp' : 'vllm'
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function runEstimate() {
  try {
    estimate.value = await api('/models/estimate', { body: est })
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function prepareDeploy() {
  error.value = ''
  try {
    action.value = await api('/deployments/prepare', { body: { ...dep, project_id: dep.project_id || null } })
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function loadDeployments() {
  try {
    deployments.value = await api('/deployments')
  } catch {
    /* shown elsewhere */
  }
}
async function cancel(id: string) {
  await api(`/deployments/${id}/cancel`, { method: 'POST' })
  loadDeployments()
}
onMounted(async () => {
  meta.value = await api('/models/meta').catch(() => null)
  loadDeployments()
  timer = window.setInterval(loadDeployments, 8000)
})
onUnmounted(() => clearInterval(timer))
</script>

<template>
  <h1>Models</h1>
  <div v-if="error" class="alert bad">{{ error }}</div>
  <div class="card">
    <h2>Verify model on Hugging Face</h2>
    <div class="row"><input v-model="repo" style="flex: 1" placeholder="org/model" /><button class="primary" @click="lookup">Look up</button></div>
    <div v-if="info" style="margin-top: 10px">
      <div class="row">
        <b>{{ info.id }}</b>
        <span class="badge">license: {{ info.license ?? 'unknown' }}</span>
        <span v-if="info.gated" class="badge warn">gated</span>
        <span class="badge">params: {{ info.params_b ?? 'unknown' }} B</span>
        <span class="badge">formats: {{ info.formats.join(', ') || 'unknown' }}</span>
        <span class="badge" :class="info.tool_calling_hint ? 'ok' : 'warn'">tool calling: {{ info.tool_calling_hint ? 'template suggests support' : 'not indicated' }}</span>
        <span v-if="info.custom_code" class="badge bad">custom code (refused)</span>
      </div>
      <p class="label">layers {{ info.shape.layers ?? '?' }}, KV heads {{ info.shape.kv_heads ?? '?' }}, head dim {{ info.shape.head_dim ?? '?' }}, max context {{ info.shape.max_context ?? '?' }}</p>
      <details v-if="info.gguf_files.length"><summary>{{ info.gguf_files.length }} GGUF files</summary>
        <div class="mono" v-for="g in info.gguf_files" :key="g">{{ g }}</div></details>
    </div>
  </div>

  <div class="card">
    <h2>VRAM estimate</h2>
    <div class="form">
      <label class="f">Params (B)<input v-model.number="est.params_b" type="number" /></label>
      <label class="f">Quantization<select v-model="est.quant"><option v-for="(_, q) in meta?.quantizations" :key="q">{{ q }}</option></select></label>
      <label class="f">Context<input v-model.number="est.context" type="number" /></label>
      <label class="f">Parallel sequences<input v-model.number="est.parallel" type="number" /></label>
      <label class="f">KV cache type<select v-model="est.kv_type"><option>fp16</option><option>bf16</option><option>fp8</option><option>q8_0</option><option>q4_0</option></select></label>
      <label class="f">GPUs<input v-model.number="est.num_gpus" type="number" /></label>
      <label class="f">VRAM per GPU (GB)<input v-model.number="est.gpu_ram_gb" type="number" /></label>
      <label class="f">Backend<select v-model="est.backend"><option>llama.cpp</option><option>vllm</option><option>sglang</option><option>ollama</option></select></label>
      <button @click="runEstimate">Estimate</button>
    </div>
    <div v-if="estimate" style="margin-top: 10px">
      <div class="row">
        <span class="badge">weights {{ estimate.weights_gb }} GB</span><span class="badge">KV {{ estimate.kv_cache_gb }} GB</span>
        <span class="badge">overhead {{ estimate.overhead_gb }} GB</span><span class="badge">total {{ estimate.total_gb }} GB</span>
        <span class="badge">per GPU {{ estimate.per_gpu_gb }} GB</span>
        <span class="badge" :class="estimate.fits === true ? 'ok' : estimate.fits === false ? 'bad' : ''">fits: {{ estimate.fits ?? 'unknown' }}</span>
      </div>
      <div v-for="n in estimate.notes" :key="n" class="label">• {{ n }}</div>
    </div>
  </div>

  <div class="card">
    <h2>Automated deployment (Vast.ai)</h2>
    <p class="muted">Rents the offer (PIN confirmation), starts the backend bound to 127.0.0.1 with a generated API key, opens an
      SSH tunnel, registers a server profile and runs streaming + tool-calling smoke tests. No public endpoint.</p>
    <div class="form">
      <label class="f">Offer ID (from Marketplace)<input v-model="dep.offer_id" /></label>
      <label class="f">Model (HF repo, GGUF: repo:QUANT)<input v-model="dep.model_id" /></label>
      <label class="f">Served model name<input v-model="dep.served_name" /></label>
      <label class="f">Backend<select v-model="dep.backend"><option>llama.cpp</option><option>vllm</option></select></label>
      <label class="f">Context<input v-model.number="dep.context" type="number" /></label>
      <label class="f">Parallel<input v-model.number="dep.parallel" type="number" /></label>
      <label class="f">Disk (GB)<input v-model.number="dep.disk_gb" type="number" /></label>
      <label class="f">Tool-call parser (vLLM)<input v-model="dep.tool_call_parser" /></label>
      <label class="f">Project ID<input v-model="dep.project_id" /></label>
      <button class="primary" :disabled="!dep.offer_id || !dep.model_id" @click="prepareDeploy">Prepare deployment…</button>
    </div>
    <p class="label">Images: <span class="mono">{{ meta?.backend_images }}</span> — pin digests for reproducibility.</p>
  </div>

  <div class="card">
    <h2>Deployments</h2>
    <div v-for="d in deployments" :key="d.id" class="card">
      <div class="row">
        <b class="mono">{{ d.id }}</b> {{ d.model_id }} <span class="badge">{{ d.backend }}</span>
        <span class="badge" :class="d.state === 'ready' ? 'ok' : d.state === 'failed' ? 'bad' : 'warn'">{{ d.state }}</span>
        <span v-if="d.instance_id" class="badge">instance {{ d.instance_id }}</span>
        <span class="badge" :class="d.tunnel_alive ? 'ok' : ''">tunnel {{ d.tunnel_alive ? 'up' : 'down' }}</span>
        <button v-if="d.running" class="danger" @click="cancel(d.id)">Cancel</button>
      </div>
      <div v-for="(s, i) in d.steps" :key="i" class="label">{{ new Date(s.ts * 1000).toLocaleTimeString() }} {{ s.step }}: {{ s.status }} {{ s.detail }}</div>
      <div v-if="d.error" class="alert bad">{{ d.error }}</div>
    </div>
    <p v-if="!deployments.length" class="muted">No deployments yet. Manual endpoints can be added any time in Settings.</p>
  </div>
  <ActionDialog v-if="action" :action="action" @close="action = null" @done="action = null; loadDeployments()" />
</template>
