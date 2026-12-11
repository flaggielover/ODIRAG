<script setup lang="ts">
import { computed } from 'vue'

import { renderSafeMarkdown } from '@/utils/safeMarkdown'

const props = defineProps<{
  content: string
  /**
   * Exact URLs that may stay clickable (e.g. the citation sources of a model
   * answer). When omitted, any absolute http(s) link is kept clickable.
   */
  allowedLinks?: readonly string[]
}>()

const html = computed(() => renderSafeMarkdown(props.content, props.allowedLinks))

function handleClick(event: MouseEvent): void {
  const target = event.target
  if (!(target instanceof Element)) return
  const anchor = target.closest('a')
  if (!(anchor instanceof HTMLAnchorElement)) return
  const raw = anchor.getAttribute('href')
  if (raw === null) {
    event.preventDefault()
    return
  }
  if (raw.startsWith('#')) return
  event.preventDefault()
  window.open(anchor.href, '_blank', 'noopener,noreferrer')
}
</script>

<template>
  <div class="markdown-content" @click="handleClick" v-html="html" />
</template>
