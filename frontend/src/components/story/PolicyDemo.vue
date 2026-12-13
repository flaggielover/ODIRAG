<script setup lang="ts">
import { computed, ref } from 'vue'
import { policies } from './sample'
const props = defineProps<{ edition: number }>()
defineEmits<{ apply: [edition: number] }>()
const day = ref((Date.UTC(2023 + props.edition, 5, 1) - Date.UTC(2023, 0, 1)) / 86400000)
const date = computed(() => new Date(Date.UTC(2023, 0, 1 + day.value)).toISOString().slice(0, 10))
const index = ref(props.edition)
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
      <div class="lifetimes" aria-hidden="true">
        <span
          v-for="(first, i) in [0, 365, 731]"
          :key="i"
          :class="{ active: i === index }"
          :style="{
            marginLeft: (first / 1277) * 100 + '%',
            width: ((i === 1 ? 366 : 365) / 1277) * 100 + '%',
          }"
        ></span>
        <i :style="{ left: (day / 1277) * 100 + '%' }" />
      </div>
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
      <h3 :key="state" :class="{ valid: state === '施行中' }">{{ state }}</h3>
      <p>
        {{
          policy.start
            ? policy.start + ' 施行，' + policy.end + ' ' + policy.reason.slice(1)
            : '征求意见稿，施行日期尚未明确。'
        }}
      </p>
      <p>条文中的补助比例为 {{ policy.rate }}%，年度上限 {{ policy.cap }} 万元。</p>
      <button class="text-button" v-if="state === '施行中'" @click="$emit('apply', index)">
        用这个版本核对原文 →
      </button>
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
  width: 88%;
}
.lifetimes {
  position: relative;
  display: grid;
  gap: 4px;
  margin-block: 2px 10px;
}
.lifetimes span {
  display: block;
  height: 7px;
  border-radius: 10px;
  background: #b3aea0;
}
.lifetimes span.active {
  background: var(--primary);
}
.lifetimes i {
  position: absolute;
  top: -4px;
  bottom: -4px;
  border-left: 2px solid var(--text);
}
h3.valid {
  color: var(--green);
}
@media (prefers-reduced-motion: no-preference) {
  .paper h3 {
    animation: arrive 0.3s var(--ease);
  }
}
</style>
