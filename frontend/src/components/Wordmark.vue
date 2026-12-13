<script setup lang="ts">
import { RouterLink } from 'vue-router'
</script>

<template>
  <RouterLink view-transition to="/overview" class="wordmark" aria-label="ODIRAG 产品首页">
    <img width="40" height="40" alt="" src="/mark.svg" />
    ODIRAG
  </RouterLink>
</template>
<style>
.wordmark {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--text);
  font:
    600 26px/1 Georgia,
    serif;
  letter-spacing: -1.2px;
  text-decoration: none;
  view-transition-name: wordmark;
}
</style>
