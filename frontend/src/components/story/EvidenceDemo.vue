<script setup lang="ts">
import { ref } from 'vue'
import { evidence, question } from './sample'
const selected = ref(0)
const source = ref<HTMLElement>()
function locate(index: number) {
  selected.value = index
  source.value?.focus({ preventScroll: true })
  source.value?.scrollIntoView({ block: 'nearest' })
}
</script>
<template>
  <div class="paired">
    <div>
      <h3>{{ question }}</h3>
      <p class="muted">依据《青屿市研发补助办法》2025 年版</p>
      <p v-for="(item, i) in evidence" :key="i" :class="{ claim: selected === i }">
        {{ item.claim }}。<button class="cite" :aria-pressed="selected === i" @click="locate(i)">
          [{{ i + 1 }}]
        </button>
      </p>
    </div>
    <article ref="source" class="paper" tabindex="-1" aria-label="对应原文">
      <small>原文节选 / 版本 3</small>
      <p v-for="(item, i) in evidence" :key="i">
        <strong>{{ item.section }} </strong><mark :class="{ lit: selected === i }">{{ item.quote }}</mark>
      </p>
      <details>
        <summary>来源与适用范围</summary>
        <p>青屿市创新局 · 2025-01-01 起施行<br />第二条 申请主体为青屿市依法登记的小微企业。</p>
      </details>
    </article>
  </div>
</template>
