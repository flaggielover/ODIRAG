<script setup lang="ts">
import { ref, watch } from 'vue'
import { X } from '@lucide/vue'

const modal = ref<HTMLDialogElement>()
watch(
  modal,
  (el, previous) => {
    previous?.close?.()
    el?.showModal?.()
  },
  { flush: 'post' },
)

defineProps<{
  open: boolean
  title: string
  width?: 'small' | 'medium' | 'large'
}>()

defineEmits<{
  close: []
}>()
</script>

<template>
  <Teleport to="body">
    <dialog
      v-if="open"
      ref="modal"
      @cancel.prevent="$emit('close')"
      @mousedown.self="$emit('close')"
      class="modal-dialog"
      :class="`modal-${width ?? 'medium'}`"
      role="dialog"
      aria-modal="true"
      :aria-label="title"
    >
      <header class="modal-header">
        <h2>{{ title }}</h2>
        <button class="icon-button" type="button" title="关闭" aria-label="关闭" @click="$emit('close')">
          <X :size="18" aria-hidden="true" />
        </button>
      </header>
      <div class="modal-body"><slot /></div>
      <footer v-if="$slots.footer" class="modal-footer"><slot name="footer" /></footer>
    </dialog>
  </Teleport>
</template>
