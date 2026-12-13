<script setup lang="ts">
import { ref } from 'vue'
import CommandPalette from '@/components/CommandPalette.vue'
const palette = ref<InstanceType<typeof CommandPalette>>()
</script>

<template>
  <RouterView v-slot="{ Component }">
    <component :is="Component" @commands="palette?.show()" />
  </RouterView>
  <CommandPalette ref="palette" />
</template>
