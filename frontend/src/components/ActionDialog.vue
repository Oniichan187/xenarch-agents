<script setup lang="ts">
// Two-phase confirmation for paid / destructive provider actions. The backend enforces the
// rules (PIN, typed confirmation, single use, expiry, budget re-check); this dialog only collects input.
import { ref } from 'vue'
import { api, errMsg } from '../api'

const props = defineProps<{ action: any }>()
const emit = defineEmits<{ (e: 'done', result: any): void; (e: 'close'): void }>()
const pin = ref('')
const confirmText = ref('')
const busy = ref(false)
const error = ref('')

async function confirm() {
  busy.value = true
  error.value = ''
  try {
    const r = await api(`/actions/${props.action.action_id}/confirm`, {
      body: { pin: pin.value || null, confirm_text: confirmText.value || null },
    })
    emit('done', r)
  } catch (e) {
    error.value = errMsg(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="modal-bg" @click.self="emit('close')">
    <div class="modal">
      <h2>Confirm action</h2>
      <p>{{ action.summary }}</p>
      <div v-if="action.decision?.warnings?.length" class="alert warn">
        <div v-for="w in action.decision.warnings" :key="w">{{ w }}</div>
      </div>
      <div v-if="action.allowed === false" class="alert bad">
        Blocked by budget rules:
        <div v-for="r in action.decision.reasons" :key="r">• {{ r }}</div>
      </div>
      <template v-else>
        <label v-if="action.requires_pin" class="f">Confirmation PIN
          <input v-model="pin" type="password" autocomplete="off" />
        </label>
        <label v-if="action.requires_confirm_text" class="f" style="margin-top: 8px">
          Type <b class="mono">{{ action.requires_confirm_text }}</b> to confirm irreversible data deletion
          <input v-model="confirmText" />
        </label>
        <p class="muted">Expires in {{ action.expires_in_s }} s. The price is re-checked on confirmation.</p>
      </template>
      <div v-if="error" class="alert bad">{{ error }}</div>
      <div class="row" style="justify-content: flex-end">
        <button @click="emit('close')">Cancel</button>
        <button v-if="action.allowed !== false" :class="action.kind === 'destroy' ? 'danger' : 'primary'" :disabled="busy" @click="confirm">
          Confirm {{ action.kind }}
        </button>
      </div>
    </div>
  </div>
</template>
