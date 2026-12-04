<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { api, errMsg } from '../api'

const error = ref('')
const ok = ref('')
const secrets = ref<any>(null)
const profiles = ref<any[]>([])
const tokens = ref<any[]>([])
const pin = reactive({ new_pin: '', old_pin: '' })
const sec = reactive({ kind: 'vast_management', id: 'default', value: '', pin: '' })
const prof = reactive<any>({ id: null, name: '', base_url: '', models: '', secret_ref: '', enabled: true })
const tok = reactive({ label: '', allowed_profiles: [] as string[], ttl_hours: 12 })
const newToken = ref('')
const tests = ref<Record<string, any>>({})

async function load() {
  try {
    ;[secrets.value, profiles.value, tokens.value] = await Promise.all([api('/secrets'), api('/profiles'), api('/tokens')])
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function run(fn: () => Promise<unknown>, msg: string) {
  error.value = ''
  ok.value = ''
  try {
    await fn()
    ok.value = msg
    load()
  } catch (e) {
    error.value = errMsg(e)
  }
}
const savePin = () => run(() => api('/security/pin', { body: { new_pin: pin.new_pin, old_pin: pin.old_pin || null } }), 'PIN saved.')
  .then(() => Object.assign(pin, { new_pin: '', old_pin: '' }))
const saveSecret = () => run(() => api('/secrets', { body: sec }), 'Secret stored in the vault.').then(() => Object.assign(sec, { value: '', pin: '' }))
async function delSecret(ref_: string) {
  const p = prompt(`PIN to delete ${ref_}`)
  if (p) await run(() => api(`/secrets/${ref_}?pin=${encodeURIComponent(p)}`, { method: 'DELETE' }), 'Secret deleted.')
}
function editProfile(p?: any) {
  Object.assign(prof, p ? { ...p, models: p.models.join(', '), secret_ref: '' } : { id: null, name: '', base_url: '', models: '', secret_ref: '', enabled: true })
}
const saveProfile = () => {
  const body = { name: prof.name, base_url: prof.base_url, models: prof.models.split(',').map((m: string) => m.trim()),
    secret_ref: prof.secret_ref || null, enabled: prof.enabled }
  return run(() => (prof.id ? api(`/profiles/${prof.id}`, { method: 'PUT', body }) : api('/profiles', { body })), 'Profile saved.')
}
async function testProfile(id: string) {
  tests.value[id] = await api(`/profiles/${id}/test`, { method: 'POST' }).catch((e) => ({ ok: false, error: errMsg(e) }))
}
const issue = () => run(async () => {
  newToken.value = (await api('/tokens', { body: tok })).token
}, 'Token issued — copy it now, it is shown once.')
onMounted(load)
</script>

<template>
  <h1>Settings</h1>
  <div v-if="error" class="alert bad">{{ error }}</div>
  <div v-if="ok" class="alert info">{{ ok }}</div>
  <div v-if="secrets && !secrets.isolation.isolated" class="alert bad">{{ secrets.isolation.explanation }}</div>

  <div class="card">
    <h2>Confirmation PIN</h2>
    <p class="muted">Required for paid actions, deletions, budget policies and secret changes. Enforced by the backend.</p>
    <div class="form">
      <label class="f">Current PIN (if set)<input v-model="pin.old_pin" type="password" /></label>
      <label class="f">New PIN (min 6)<input v-model="pin.new_pin" type="password" /></label>
      <button class="primary" @click="savePin">Save PIN</button>
    </div>
  </div>

  <div class="card">
    <h2>Credential vault</h2>
    <p class="muted">Values are write-only: they are encrypted with DPAPI in the service context and never shown again.</p>
    <table v-if="secrets?.secrets.length"><thead><tr><th>Reference</th><th>Kind</th><th></th></tr></thead>
      <tbody><tr v-for="s in secrets.secrets" :key="s.ref"><td class="mono">{{ s.ref }}</td><td>{{ s.kind }} <span v-if="s.readable === false" class="badge bad" title="Cannot be decrypted (service account password was reset). Delete and store it again.">unreadable</span></td>
        <td><button class="danger" @click="delSecret(s.ref)">Delete</button></td></tr></tbody></table>
    <div class="form" style="margin-top: 10px">
      <label class="f">Kind<select v-model="sec.kind">
        <option value="vast_management">Vast.ai management key (id: default)</option><option value="inference">Inference key</option>
        <option value="huggingface">Hugging Face token (id: default)</option><option value="ssh">SSH</option><option value="other">Other</option></select></label>
      <label class="f">ID<input v-model="sec.id" /></label>
      <label class="f">Value<input v-model="sec.value" type="password" autocomplete="off" /></label>
      <label class="f">PIN<input v-model="sec.pin" type="password" /></label>
      <button class="primary" :disabled="!sec.value" @click="saveSecret">Store</button>
    </div>
    <p class="muted">GitHub credentials are intentionally not stored here: Git pushes happen only from your trusted host workflow.</p>
  </div>

  <div class="card">
    <h2>Server profiles (OpenAI-compatible upstreams)</h2>
    <p class="muted">Change base URL, model or key here when your endpoint changes — no batch files to edit.</p>
    <table v-if="profiles.length"><thead><tr><th>Name</th><th>Base URL</th><th>Models</th><th>Key</th><th>Provider</th><th></th></tr></thead>
      <tbody><tr v-for="p in profiles" :key="p.id"><td><b>{{ p.name }}</b></td><td class="mono">{{ p.base_url }}</td><td>{{ p.models.join(', ') }}</td>
        <td>{{ p.has_secret ? 'vault' : 'none' }}</td><td>{{ p.provider }}{{ p.instance_id ? ' #' + p.instance_id : '' }}</td>
        <td class="row"><button @click="editProfile(p)">Edit</button><button @click="testProfile(p.id)">Test</button>
          <span v-if="tests[p.id]" class="badge" :class="tests[p.id].ok ? 'ok' : 'bad'">{{ tests[p.id].ok ? `ok ${tests[p.id].latency_ms} ms` : tests[p.id].error ?? tests[p.id].status }}</span>
          <span v-if="tests[p.id]?.configured_but_missing?.length" class="badge warn">missing upstream: {{ tests[p.id].configured_but_missing.join(', ') }}</span></td></tr></tbody></table>
    <div class="form" style="margin-top: 10px">
      <label class="f">Name<input v-model="prof.name" /></label>
      <label class="f">Base URL (…/v1)<input v-model="prof.base_url" placeholder="https://host/v1" /></label>
      <label class="f">Models (comma separated)<input v-model="prof.models" /></label>
      <label class="f">Key reference<select v-model="prof.secret_ref"><option value="">none / keep</option>
        <option v-for="s in secrets?.secrets.filter((x: any) => x.kind === 'inference')" :key="s.ref" :value="s.ref">{{ s.ref }}</option></select></label>
      <label class="f"><span><input v-model="prof.enabled" type="checkbox" /> enabled</span></label>
      <button class="primary" @click="saveProfile">{{ prof.id ? 'Update' : 'Add' }} profile</button>
      <button v-if="prof.id" @click="editProfile()">New</button>
    </div>
  </div>

  <div class="card">
    <h2>Local proxy tokens</h2>
    <p class="muted">For tools other than Xenarch agents (e.g. an IDE). Use base URL <span class="mono">http://127.0.0.1:8766/v1</span>.</p>
    <div class="form">
      <label class="f">Label<input v-model="tok.label" /></label>
      <label class="f">Profiles<select v-model="tok.allowed_profiles" multiple><option v-for="p in profiles" :key="p.id" :value="p.id">{{ p.name }}</option></select></label>
      <label class="f">Valid (hours)<input v-model.number="tok.ttl_hours" type="number" /></label>
      <button class="primary" :disabled="!tok.label" @click="issue">Issue token</button>
    </div>
    <div v-if="newToken" class="alert warn mono">{{ newToken }}</div>
    <table v-if="tokens.length" style="margin-top: 10px"><thead><tr><th>Label</th><th>Agent</th><th>Expires</th><th>State</th><th></th></tr></thead>
      <tbody><tr v-for="t in tokens" :key="t.id"><td>{{ t.label }}</td><td class="mono">{{ t.agent_id ?? '—' }}</td>
        <td>{{ t.expires_at ? new Date(t.expires_at * 1000).toLocaleString() : 'never' }}</td>
        <td><span class="badge" :class="t.revoked ? 'bad' : 'ok'">{{ t.revoked ? 'revoked' : 'active' }}</span></td>
        <td><button v-if="!t.revoked" @click="run(() => api(`/tokens/${t.id}`, { method: 'DELETE' }), 'Revoked.')">Revoke</button></td></tr></tbody></table>
  </div>
</template>
