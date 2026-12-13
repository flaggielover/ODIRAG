<script setup lang="ts">
import { computed, ref } from 'vue'
import { policies } from './sample'
const day = ref(882)
const date = computed(() => new Date(Date.UTC(2023, 0, 1 + day.value)).toISOString().slice(0, 10))
const index = ref(2)
const policy = computed(() => policies[index.value]!)
const state = computed(() => {
  const p = policy.value
  if (!p.start) return '不确定'
  if (date.value < p.start) return '尚未施行'
  return date.value < p.end ? '施行中' : p.reason
})
</script>
<template>
  <div class="paired">
    <div>
      <h3>查询日期 {{ date }}</h3>
      <input
        v-model.number="day"
        type="range"
        min="0"
        max="1277"
        aria-label="查询日期"
        :aria-valuetext="date"
      />
      <div class="years">
        <span v-for="year in [2023, 2024, 2025, 2026]" :key="year">{{ year }}</span>
      </div>
      <p class="muted">拖动日期，检查所选版本在当天的效力。</p>
      <div class="tools">
        <button
          v-for="(p, i) in policies"
          :key="i"
          class="choice"
          :aria-pressed="index === i"
          @click="index = i"
        >
          {{ p.start.slice(0, 4) || '草案' }}
        </button>
      </div>
    </div>
    <article class="paper" aria-live="polite">
      <small>青屿市研发补助办法 / 版本 {{ policy.version }}</small>
      <h3>{{ state }}</h3>
      <p>
        {{
          policy.start
            ? policy.start + ' 施行，' + policy.end + ' ' + policy.reason.slice(1)
            : '征求意见稿，施行日期尚未明确。'
        }}
      </p>
      <p>条文中的补助比例为 {{ policy.rate }}%，年度上限 {{ policy.cap }} 万元。</p>
    </article>
  </div>
</template>
<style scoped>
input {
  width: 100%;
  accent-color: var(--clay);
  height: 34px;
}
.years {
  display: flex;
  justify-content: space-between;
  margin: 0 0 24px;
  font: 14px var(--mono);
  width: 90%;
}
</style>
