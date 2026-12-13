<script setup lang="ts">
import { computed, ref } from 'vue'
import { example } from './sample'
const edition = defineModel<number>('edition', { required: true })
const sample = computed(() => example(edition.value))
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
      <label
        >政策版本
        <select v-model.number="edition" class="select" style="width: auto">
          <option v-for="n in 3" :key="n" :value="n - 1">{{ 2022 + n }} 年版</option>
        </select></label
      >
      <h3>{{ sample.question }}</h3>
      <p class="muted">依据《青屿市研发补助办法》{{ sample.year }} 年版</p>
      <p v-for="(item, i) in sample.evidence" :key="i" :class="{ claim: selected === i }">
        {{ item.claim }}。<button class="cite" :aria-pressed="selected === i" @click="locate(i)">
          [{{ i + 1 }}]
        </button>
      </p>
    </div>
    <article ref="source" class="paper" tabindex="-1" aria-label="对应原文">
      <small>原文节选 / 版本 {{ sample.version }}</small>
      <p v-for="(item, i) in sample.evidence" :key="i">
        <strong>{{ item.section }} </strong><mark :class="{ lit: selected === i }">{{ item.quote }}</mark>
      </p>
      <details>
        <summary>来源与适用范围</summary>
        <p>青屿市创新局 · {{ sample.start }} 起施行<br />第二条 申请主体为青屿市依法登记的小微企业。</p>
      </details>
    </article>
  </div>
</template>
