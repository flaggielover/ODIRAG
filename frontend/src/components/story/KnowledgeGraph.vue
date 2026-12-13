<script setup lang="ts">
import { computed, ref } from 'vue'
import { Plus, Minus } from '@lucide/vue'
import { example } from './sample'
const props = defineProps<{ edition: number }>()
const sample = example(props.edition)
const nodes = ref([
  { name: '补助办法', x: 50, y: 46, desc: '青屿市研发补助办法 · ' + sample.year + ' 年版' },
  { name: '创新局', x: 20, y: 22, desc: '办法的发布机构。' },
  { name: '小微企业', x: 78, y: 24, desc: '第二条规定的申请主体。' },
  { name: '第六条', x: 24, y: 71, desc: sample.evidence[0]!.quote },
  { name: '第七条', x: 77, y: 72, desc: sample.evidence[1]!.quote },
  { name: '研发支出', x: 49, y: 88, desc: '项目须提供支出凭证。' },
  { name: '受理窗口', x: 50, y: 12, desc: '第九条规定的核定结果通知渠道。' },
])
const edges = [
  { from: 0, to: 1, type: '发布' },
  { from: 0, to: 2, type: '适用' },
  { from: 0, to: 3, type: '条款' },
  { from: 0, to: 4, type: '条款' },
  { from: 3, to: 5, type: '条款', extra: true },
  { from: 2, to: 6, type: '适用', extra: true },
]
const filter = ref('全部')
const expanded = ref(false)
const selected = ref(0)
function nudge(e: KeyboardEvent, i: number) {
  if (!e.key.startsWith('Arrow')) return
  e.preventDefault()
  const item = nodes.value[i]!
  item.x = Math.min(87, Math.max(13, item.x + (e.key === 'ArrowLeft' ? -3 : e.key === 'ArrowRight' ? 3 : 0)))
  item.y = Math.min(92, Math.max(8, item.y + (e.key === 'ArrowUp' ? -3 : e.key === 'ArrowDown' ? 3 : 0)))
}
const zoom = ref(1)
const plot = ref<HTMLElement>()
const links = computed(() =>
  edges.filter((e) => (expanded.value || !e.extra) && (filter.value === '全部' || filter.value === e.type)),
)
const shown = computed(() => new Set(links.value.flatMap((e) => [e.from, e.to])))
function move(e: PointerEvent, i: number) {
  if (!(e.target as Element).hasPointerCapture(e.pointerId)) return
  const box = plot.value!.getBoundingClientRect()
  const item = nodes.value[i]!
  item.x = Math.min(87, Math.max(13, (100 * (e.clientX - box.left)) / box.width))
  item.y = Math.min(92, Math.max(8, (100 * (e.clientY - box.top)) / box.height))
}
function toggleLinks() {
  expanded.value = !expanded.value
  selected.value = 0
  filter.value = '全部'
}
function startDrag(event: PointerEvent, index: number) {
  const button = event.currentTarget as HTMLElement
  button.setPointerCapture(event.pointerId)
  selected.value = index
}
</script>
<template>
  <div class="tools">
    <strong>{{ sample.year }} 年版</strong>
    <select v-model="filter" class="select" aria-label="关系筛选" @change="selected = 0">
      <option v-for="name in ['全部', '发布', '适用', '条款']" :key="name" :value="name">
        {{ name }}关系
      </option>
    </select>
    <button class="icon-button" aria-label="缩小" :disabled="zoom <= 1" @click="zoom -= 0.25">
      <Minus :size="18" />
    </button>
    {{ zoom * 100 }}%
    <button class="icon-button" aria-label="放大" :disabled="zoom >= 2" @click="zoom += 0.25">
      <Plus :size="18" />
    </button>
    <button class="choice" @click="toggleLinks()">
      {{ expanded ? '收起关联' : '展开条款与企业关联' }}
    </button>
  </div>
  <div class="viewport">
    <div ref="plot" class="plot" :style="{ width: zoom * 100 + '%', height: zoom * 330 + 'px' }">
      <svg width="100%" height="100%" aria-hidden="true">
        <line
          v-for="link in links"
          :key="link.to"
          :x1="nodes[link.from]!.x + '%'"
          :y1="nodes[link.from]!.y + '%'"
          :x2="nodes[link.to]!.x + '%'"
          :y2="nodes[link.to]!.y + '%'"
          :stroke="link.from === selected || link.to === selected ? '#b9512e' : '#969285'"
          :class="{ linked: link.from === selected || link.to === selected }"
          stroke-dasharray="6 4"
        />
      </svg>
      <button
        v-for="(item, i) in nodes"
        v-show="shown.has(i)"
        :key="i"
        :style="{ left: item.x + '%', top: item.y + '%' }"
        :aria-pressed="selected === i"
        @keydown="nudge($event, i)"
        @click="selected = i"
        @pointerdown="startDrag($event, i)"
        @pointermove="move($event, i)"
      >
        {{ item.name }}
      </button>
    </div>
  </div>
  <small>拖动节点或用方向键调整位置，选择节点查看详情。</small>
  <p aria-live="polite">
    <strong>{{ nodes[selected]?.name }}</strong> {{ nodes[selected]?.desc }}
  </p>
</template>
<style scoped>
.tools .select {
  width: auto;
}
.viewport {
  overflow: auto;
  height: 332px;
  background: radial-gradient(#c7bfb3 0.7px, transparent 0.9px) 0 0/18px 18px;
  border: var(--rule);
  margin: 18px 0;
}
.plot {
  position: relative;
  min-width: 320px;
}
.plot button {
  position: absolute;
  touch-action: none;
  cursor: grab;
  transform: translate(-50%, -50%);
  padding: 10px 14px;
  border: 1px solid var(--border-strong);
  border-radius: 50px;
  background: var(--surface);
  font-size: 14px;
  white-space: nowrap;
}
.plot button[aria-pressed='true'] {
  background: var(--primary);
  color: white;
}
@media (prefers-reduced-motion: no-preference) {
  .linked {
    animation: travel 2s linear 2;
  }
  @keyframes travel {
    to {
      stroke-dashoffset: -60;
    }
  }
}
.viewport {
  border-radius: 12px;
  background-color: var(--surface);
}
.plot button[aria-pressed='true'] {
  box-shadow: 0 0 0 6px #c17a5b30;
}
</style>
