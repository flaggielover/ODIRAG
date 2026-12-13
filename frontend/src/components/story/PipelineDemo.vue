<script setup lang="ts">
import { MessageCircle, ScanSearch, ListChecks, BookOpenText, ArrowRight } from '@lucide/vue'
import { onMounted, onBeforeUnmount, ref } from 'vue'
import { question, evidence } from './sample'
const stage = ref(0)
const stepsEl = ref<HTMLDivElement>()
const scrollMode = matchMedia(
  '(min-width: 960px) and (min-height: 820px) and (prefers-reduced-motion: no-preference)',
)
let manual = false
function followScroll() {
  if (!scrollMode.matches || manual) return
  const track = stepsEl.value?.closest<HTMLElement>('.track')
  const section = track?.parentElement
  if (!track || !section) return
  const distance = track.offsetTop
  const max = section.clientHeight - track.offsetHeight
  if (max > 0) stage.value = Math.min(3, Math.max(0, Math.floor((4 * distance) / max)))
}
function selectStage(value: number) {
  manual = true
  stage.value = value
}
onMounted(() => {
  followScroll()
  window.addEventListener('scroll', followScroll, { passive: true })
})
onBeforeUnmount(() => window.removeEventListener('scroll', followScroll))
const steps = [
  {
    name: 'Understand',
    label: '理解问题',
    icon: MessageCircle,
    detail: '把问题拆成两个检索目标，保留地区和日期。',
    payload: '青屿市 · 2025-06 / 研发补助比例、年度上限',
  },
  {
    name: 'Retrieve',
    label: '检索文档',
    icon: ScanSearch,
    detail: '关键词与向量检索并行，合并候选段落。',
    payload: '研发补助办法 / 2024 年版、2025 年版、征求意见稿',
  },
  {
    name: 'Verify',
    label: '核验证据',
    icon: ListChecks,
    detail: '对照施行日期，排除已废止的旧版和未生效的草案。',
    payload: '2025 年版 / 第六条、第七条',
  },
  {
    name: 'Answer',
    label: '生成回答',
    icon: BookOpenText,
    detail: '每个结论对应一处原文。继续向下查看引文。',
    payload: evidence.map((e, i) => e.claim + ' [' + (i + 1) + ']').join('，') + '。',
  },
]
</script>
<template>
  <div ref="stepsEl" class="steps">
    <button v-for="(step, i) in steps" :key="step.name" :aria-pressed="stage === i" @click="selectStage(i)">
      <span><component :is="step.icon" :size="25" :stroke-width="1.5" /></span>
      {{ step.label }}<small lang="en">{{ step.name }}</small>
      <svg v-if="i < 3" viewBox="0 0 100 5" preserveAspectRatio="none" aria-hidden="true">
        <path d="M0 2.5H100" stroke="#b8ac98" />
        <path :key="stage" d="M0 2.5H100" :class="{ flow: stage >= i }" stroke-width="2" />
      </svg>
    </button>
  </div>
  <div class="result" aria-live="polite">
    <div :key="stage">
      <strong>0{{ stage + 1 }} {{ steps[stage]?.detail }}</strong>
      <p>{{ steps[stage]?.payload }}</p>
    </div>
    <button class="button" @click="selectStage((stage + 1) % 4)">
      {{ stage === 3 ? '重新演示' : '下一步' }} <ArrowRight :size="16" />
    </button>
  </div>
  <details class="trace-demo" @toggle="manual = true">
    <summary>展开检索轨迹 / Retrieval Trace</summary>
    <p>{{ question }}</p>
    <dl>
      <dt>子查询</dt>
      <dd>研发支出的补助比例 · 单家企业年度上限</dd>
      <dt>检索策略</dt>
      <dd>BM25 + 向量召回 → 融合 → 重排</dd>
      <dt>候选文档</dt>
      <dd>青屿市研发补助办法 · 2024 年版 / 2025 年版 / 草案</dd>
      <dt>重排与筛选</dt>
      <dd>2025 年版第六、七条进入上下文。旧版与草案不适用。</dd>
      <dt>演示预算</dt>
      <dd>最多 2 轮，每轮 3 篇候选文档</dd>
      <dt>停止条件</dt>
      <dd>第 1 轮已覆盖两项声明，停止追加检索。</dd>
    </dl>
  </details>
</template>
