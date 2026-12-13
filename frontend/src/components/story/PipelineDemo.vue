<script setup lang="ts">
import {
  MessageCircle,
  ScanSearch,
  ListChecks,
  BookOpenText,
  ArrowRight,
  Play,
  Pause,
  Check,
  Minus,
} from '@lucide/vue'
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { policies, example } from './sample'

defineEmits<{ evidence: [] }>()
const edition = defineModel<number>('edition', { required: true })
const sample = computed(() => example(edition.value))
const spend = ref(120)
const raw = computed(() => (spend.value * sample.value.rate) / 100)
const amount = computed(() => Math.min(raw.value, sample.value.cap))
const stage = ref(0)
const sheet = ref<HTMLElement>()
const playing = ref(false)
let timer: number | undefined
let observer: IntersectionObserver
let started = false
const reduced = matchMedia('(prefers-reduced-motion: reduce)')
function stop() {
  playing.value = false
  clearInterval(timer)
}
function selectStage(i: number) {
  started = true
  stop()
  stage.value = i
}
function play() {
  if (playing.value) return stop()
  started = true
  if (stage.value === 3) stage.value = 0
  playing.value = true
  timer = window.setInterval(() => {
    stage.value++
    if (stage.value === 3) stop()
  }, 2600)
}
function preference() {
  if (reduced.matches) stop()
}
onMounted(() => {
  observer = new IntersectionObserver(
    ([entry]) => {
      if (!entry?.isIntersecting) stop()
      else if (!started && !reduced.matches) play()
    },
    { threshold: 0.4 },
  )
  observer.observe(sheet.value!)
  reduced.addEventListener('change', preference)
})
onBeforeUnmount(() => {
  stop()
  observer.disconnect()
  reduced.removeEventListener('change', preference)
})
watch(edition, () => selectStage(2))
watch(spend, () => selectStage(3))

const steps = [
  { name: 'Understand', label: '理解问题', icon: MessageCircle, detail: '拆分问题，保留地区和日期。' },
  { name: 'Retrieve', label: '检索文档', icon: ScanSearch, detail: '合并关键词和向量检索的候选版本。' },
  { name: 'Verify', label: '核验证据', icon: ListChecks, detail: '核对生效区间，保留第六条与第七条。' },
  { name: 'Answer', label: '生成回答', icon: BookOpenText, detail: '按比例试算，再核对年度上限。' },
]
</script>
<template>
  <div class="inputs">
    <p class="query">{{ sample.question }}</p>
    <div class="tools">
      <button
        v-for="n in 3"
        :key="n"
        class="choice"
        :aria-pressed="edition === n - 1"
        @click="edition = n - 1"
      >
        {{ 2022 + n }} 年
      </button>
    </div>
    <label
      >核定研发支出 <strong>{{ spend }} 万元</strong>
      <input
        v-model.number="spend"
        type="range"
        min="0"
        max="400"
        step="10"
        :aria-valuetext="spend + ' 万元'"
        aria-label="核定研发支出"
      />
    </label>
    <div class="equation">
      <span>预计补助</span>
      <output>{{ amount }} <small>万元</small></output>
      <small
        >{{ spend }} × {{ sample.rate }}%
        {{ raw > sample.cap ? '超出上限，按上限计' : '，年度上限 ' + sample.cap + ' 万元' }}</small
      >
    </div>
  </div>
  <div ref="sheet" class="demo-sheet">
    <header>
      <span>检索推演 · 0{{ stage + 1 }} / 04</span>
      <button type="button" class="text-button" @click="play">
        <component :is="playing ? Pause : Play" :size="14" />{{
          playing ? '暂停推演' : stage === 3 ? '重新播放' : '连续播放'
        }}
      </button>
    </header>
    <div class="steps">
      <button v-for="(step, i) in steps" :key="step.name" :aria-pressed="stage === i" @click="selectStage(i)">
        <span><component :is="step.icon" :size="24" :stroke-width="1.6" /></span>
        {{ step.label }}<small lang="en">{{ step.name }}</small>
        <svg v-if="i < 3" viewBox="0 0 100 5" preserveAspectRatio="none" aria-hidden="true">
          <path d="M0 2.5H100" stroke="#b8ac98" />
          <path :key="stage" d="M0 2.5H100" :class="{ flow: stage >= i }" stroke-width="2" />
        </svg>
      </button>
    </div>
    <div class="result" aria-live="polite">
      <div :key="stage + '-' + edition">
        <strong>{{ steps[stage]?.detail }}</strong>
        <div v-if="stage === 0" class="terms">
          <span
            v-for="term in ['青屿市', sample.year + ' 年 6 月', '研发补助比例', '单家企业上限']"
            :key="term"
            >{{ term }}</span
          >
        </div>
        <div v-else-if="stage === 1 || stage === 2" class="matches">
          <div v-for="(p, i) in policies" :key="i" :class="{ chosen: stage === 2 && i === edition }">
            <component v-if="stage === 2" :is="i === edition ? Check : Minus" :size="15" />
            {{ p.start ? p.start.slice(0, 4) + ' 年版' : '征求意见稿' }}
            <span>{{
              stage === 1
                ? p.rate + '% · 上限 ' + p.cap + ' 万元'
                : !p.start
                  ? '日期未定'
                  : i === edition
                    ? '施行中'
                    : i > edition
                      ? '尚未施行'
                      : p.reason
            }}</span>
          </div>
        </div>
        <p v-else>
          {{ sample.year }} 年按核定支出的 {{ sample.rate }}% 补助，每家企业每年最高
          {{ sample.cap }} 万元。本例可申请 <b>{{ amount }} 万元</b>。
        </p>
      </div>
      <button v-if="stage !== 3" class="button" @click="selectStage(stage + 1)">
        下一步 <ArrowRight :size="16" />
      </button>
      <a v-else class="button" href="#explore" @click="$emit('evidence')"
        >核对原文 <ArrowRight :size="16"
      /></a>
    </div>
    <details class="trace-demo" @toggle="selectStage(stage)">
      <summary>展开检索轨迹 / Retrieval Trace</summary>
      <dl>
        <dt>子查询</dt>
        <dd>研发支出的补助比例 · 单家企业年度上限</dd>
        <dt>检索策略</dt>
        <dd>BM25 + 向量召回 → 融合 → 重排</dd>
        <dt>候选文档</dt>
        <dd>青屿市研发补助办法 · 2023 至 2025 年版及草案</dd>
        <dt>重排与筛选</dt>
        <dd>{{ sample.year }} 年版第六、七条进入上下文，排除查询日期之外的版本及草案。</dd>
        <dt>演示预算</dt>
        <dd>最多 2 轮，每轮 4 篇候选文档</dd>
        <dt>停止条件</dt>
        <dd>第 1 轮已覆盖两项声明，停止追加检索。</dd>
      </dl>
    </details>
  </div>
</template>
<style scoped>
.query {
  font-size: clamp(20px, 1.6vw, 26px);
  margin: 14px 0;
  font-weight: 600;
}
.inputs label {
  display: block;
  margin: 22px 0 12px;
}
.inputs label strong {
  float: right;
}
.inputs input {
  display: block;
  width: 100%;
  height: 28px;
  accent-color: var(--primary);
  margin: 4px 0;
  cursor: ew-resize;
}
.equation {
  display: grid;
  grid-template-columns: auto 1fr;
  align-items: center;
  gap: 6px 20px;
  border-top: var(--rule);
  padding-top: 14px;
}
.equation output {
  font: 500 40px/1 var(--serif);
  color: var(--primary);
}
.equation small:last-child {
  grid-column: 1/-1;
}
.demo-sheet {
  background: #e6ebe2;
  border-radius: 16px;
  padding: 20px 24px 8px;
  min-width: 0;
}
.demo-sheet header,
.matches > div {
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
  font-size: 14px;
}
.result {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  min-height: 174px;
  padding: 14px 20px;
}
.story .result a {
  color: white;
}
.matches span {
  margin-left: auto;
}
.matches,
.terms {
  margin-top: 10px;
}
.matches .chosen {
  color: #245437;
  font-weight: bold;
  background: #e4efdd;
}
.terms {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.terms span {
  padding: 4px 8px;
  border-radius: 4px;
  background: #f7e7d7;
  font-size: 14px;
}
.trace-demo {
  margin: 4px 0;
}
@media (min-width: 960px) {
  .track > .demo-sheet {
    grid-area: 1/2/5/3;
    align-self: center;
  }
}
@media (max-width: 959px) {
  .demo-sheet {
    margin-top: 24px;
  }
}
@media (max-width: 680px) {
  .demo-sheet {
    padding: 14px 10px 6px;
  }
  .result {
    grid-template-columns: 1fr;
    justify-items: start;
    font-size: 14px;
  }
  .demo-sheet header,
  .demo-sheet .text-button,
  .matches > div {
    font-size: 13px;
  }
  .trace-demo {
    font-size: 14px;
  }
}
@media (prefers-reduced-motion: no-preference) {
  .matches > div,
  .terms span {
    animation: arrive 0.4s var(--ease) backwards;
  }
  :is(.matches > div, .terms span):nth-child(2) {
    animation-delay: 80ms;
  }
  :is(.matches > div, .terms span):nth-child(3) {
    animation-delay: 160ms;
  }
  :is(.matches > div, .terms span):nth-child(4) {
    animation-delay: 240ms;
  }
}
</style>
