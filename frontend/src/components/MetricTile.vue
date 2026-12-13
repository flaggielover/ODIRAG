<script setup lang="ts">
import type { Component } from 'vue'

defineProps<{
  interaction?: { selected: boolean }
  label: string
  value: string | number
  detail?: string
  icon?: Component
  tone?: 'default' | 'positive' | 'warning' | 'danger'
}>()
</script>

<template>
  <component
    :is="interaction ? 'button' : 'article'"
    :type="interaction ? 'button' : undefined"
    :aria-pressed="interaction?.selected"
    class="metric-tile"
    :class="`metric-${tone ?? 'default'}`"
  >
    <span class="metric-label">
      <component :is="icon" v-if="icon" :size="17" aria-hidden="true" />
      <span>{{ label }}</span>
    </span>
    <strong>{{ value }}</strong>
    <span v-if="detail" class="metric-detail">{{ detail }}</span>
  </component>
</template>
