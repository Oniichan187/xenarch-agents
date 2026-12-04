<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { api, errMsg } from '../api'

const projects = ref<any[]>([])
const error = ref('')
const np = reactive({ name: '', kind: 'windows', authorized: false, notes: '' })
const current = ref<any>(null)
const authorizedFile = ref(false)
const uploading = ref(false)
const artifact = ref<any>(null)
const dragging = ref(false)

async function load() {
  try {
    projects.value = await api('/projects')
    if (current.value) current.value = projects.value.find((p) => p.id === current.value.id) ?? null
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function create() {
  error.value = ''
  try {
    await api('/projects', { body: np })
    np.name = ''
    np.authorized = false
    load()
  } catch (e) {
    error.value = errMsg(e)
  }
}
async function upload(files: FileList | null | undefined) {
  if (!files?.length || !current.value) return
  if (!authorizedFile.value) {
    error.value = 'Confirm that you own or are authorized to analyze this file.'
    return
  }
  uploading.value = true
  error.value = ''
  try {
    for (const f of Array.from(files)) {
      const form = new FormData()
      form.append('file', f)
      form.append('authorized', 'true')
      artifact.value = await api(`/projects/${current.value.id}/artifacts`, { form })
    }
    load()
  } catch (e) {
    error.value = errMsg(e)
  } finally {
    uploading.value = false
  }
}
async function open(id: string) {
  artifact.value = await api(`/artifacts/${id}`)
}
onMounted(load)
</script>

<template>
  <h1>Reverse Engineering</h1>
  <div class="alert info">For software you own or are explicitly authorized to analyze. Files are never executed on the host:
    import → SHA-256 + content-based type → read-only original → static analysis → evidence (observed / inferred / not examined).
    Deeper analysis (JADX, Ghidra, radare2, ILSpy, capa) runs in the analysis VM. Full original source recovery is not promised.</div>
  <div v-if="error" class="alert bad">{{ error }}</div>
  <div class="card">
    <h2>New project</h2>
    <div class="form">
      <label class="f">Name<input v-model="np.name" /></label>
      <label class="f">Type<select v-model="np.kind"><option>windows</option><option>android</option><option>mixed</option></select></label>
      <label class="f"><span><input v-model="np.authorized" type="checkbox" /> I own / am authorized to analyze these artifacts</span></label>
      <button class="primary" :disabled="!np.name || !np.authorized" @click="create">Create</button>
    </div>
  </div>
  <div class="grid">
    <div v-for="p in projects" :key="p.id" class="card" style="cursor: pointer" :style="current?.id === p.id ? 'border-color: var(--accent)' : ''" @click="current = p">
      <b>{{ p.name }}</b> <span class="badge">{{ p.kind }}</span>
      <div class="label mono">{{ p.id }}</div><div class="label">{{ p.artifacts.length }} artifact(s)</div>
    </div>
  </div>
  <div v-if="current" class="card">
    <h2>{{ current.name }}</h2>
    <label class="row"><input v-model="authorizedFile" type="checkbox" /> I own / am authorized to analyze the files I import</label>
    <div class="card" :style="dragging ? 'border-color: var(--accent)' : ''" style="text-align: center; margin-top: 10px"
         @dragover.prevent="dragging = true" @dragleave="dragging = false" @drop.prevent="dragging = false; upload($event.dataTransfer?.files)">
      Drop APK / EXE / DLL here or <input type="file" multiple @change="upload(($event.target as HTMLInputElement).files)" />
      <div v-if="uploading" class="muted">hashing and analyzing…</div>
    </div>
    <table v-if="current.artifacts.length">
      <thead><tr><th>File</th><th>Type</th><th>Size</th><th>SHA-256</th><th></th></tr></thead>
      <tbody><tr v-for="a in current.artifacts" :key="a.id"><td>{{ a.filename }}</td><td>{{ a.file_type }}</td><td>{{ a.size }}</td>
        <td class="mono">{{ a.sha256 }}</td><td><button @click="open(a.id)">Evidence</button></td></tr></tbody>
    </table>
  </div>
  <div v-if="artifact" class="card">
    <h2>Evidence: {{ artifact.filename ?? artifact.classification?.label }}</h2>
    <template v-for="sec in ['observed', 'inferred', 'not_examined']" :key="sec">
      <div class="label" style="margin-top: 8px">{{ sec.replace('_', ' ') }}</div>
      <pre>{{ JSON.stringify(artifact.analysis?.[sec] ?? null, null, 2) }}</pre>
    </template>
  </div>
</template>
