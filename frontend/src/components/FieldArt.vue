<script setup lang="ts">
import { ArrowLeft, ArrowRight, Pause, Play } from '@lucide/vue'
import { onBeforeUnmount, onMounted, ref } from 'vue'

import { flock } from './story/landscape'
const canvas = ref<HTMLCanvasElement>()
const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')
const paused = ref(reduced.matches)
const figure = ref(0)
const names = ['循迹', '证据链', '知识场', '语义流']
const plates = new Map<number, HTMLImageElement>()
function prepare(index: number) {
  if (index > 1 || plates.has(index)) return
  const image = new Image()
  image.decoding = 'async'
  image.onload = () => {
    if (index === figure.value) draw()
  }
  image.onerror = () => {
    if (index === figure.value) change(2 - index)
    plates.delete(index)
  }
  plates.set(index, image)
  image.src = index === 0 ? '/prints/day.webp' : '/prints/night.webp'
}
const scrub = ref(0)
let dragging = false
let origin = 0
let offset = 0
function scrubTo(event: Event) {
  setPaused(true)
  seek((event.target as HTMLInputElement).valueAsNumber)
}
function seek(t: number) {
  scrub.value = Math.max(0, Math.min(100, t))
  phase = (scrub.value / 100) * tau
  draw()
}
function start(e: PointerEvent) {
  canvas.value!.setPointerCapture(e.pointerId)
  origin = e.clientX
  offset = scrub.value
  dragging = true
}
function track(e: PointerEvent) {
  const width = canvas.value!.clientWidth
  if (dragging) seek((offset + ((e.clientX - origin) / width) * 100 + 100) % 100)
  else move((2 * e.offsetX) / width - 1)
}
const tau = 2 * Math.PI
const { cos, sin } = Math
let phase = 0,
  morph = 0,
  target = 0,
  tilt = 0,
  pointer = 0
let frame = 0,
  last = 0,
  visible = false
let observer: IntersectionObserver
let resize: ResizeObserver

// Sweep an elliptical section around a folded ring. The changing section
// angle determines where individual strands gather into darker ridges.
function draw() {
  const ctx = canvas.value?.getContext('2d')
  if (!ctx) return
  const w = ctx.canvas.width
  if (!w) return
  if (figure.value < 2) {
    const night = figure.value === 1
    const plate = plates.get(figure.value)
    if (!plate?.naturalWidth) return
    const zoom = 1.045 + 0.03 * sin(phase)
    ctx.setTransform(w / 800, 0, 0, ctx.canvas.height / 600, 0, 0)
    ctx.translate(400 * (1 - zoom) + tilt * 5, 300 * (1 - zoom))
    ctx.scale(zoom, zoom)
    ctx.drawImage(plate, 0, 0, 800, 600)
    flock(ctx, phase / 0.33, tilt, night)
    return
  }
  ctx.setTransform(1, 0, 0, 1, 0, 0)
  ctx.clearRect(0, 0, w, ctx.canvas.height)
  const scale = ctx.canvas.height / 560
  ctx.setTransform(scale, 0, 0, scale, 0, 0)

  ctx.translate(w / scale / 2, 280)
  ctx.scale(0.9, 0.9)
  ctx.rotate(-0.44 + tilt * 0.24)
  const wave = phase + (morph * tau) / 3
  const fold = 0.82 + 0.28 * sin((morph * tau) / 3 + phase)
  ctx.strokeStyle = '#b64d27'
  ctx.lineWidth = 1.04
  ctx.globalAlpha = 0.83
  for (let i = 0; i < 184; i++) {
    const a = (tau * i) / 184
    const ring = 178 + 22 * sin(3 * a + wave) + 13 * cos(2 * a - wave)
    const x = ring * cos(a),
      y = ring * sin(a) * 0.86
    const angle = a + fold * sin(2 * a + wave) + 0.42 + tilt * 0.52
    const radius = 99 + 23 * cos(3 * a - wave) + 8 * sin(a + wave)
    ctx.beginPath()
    ctx.ellipse(x, y, radius, 42 + 21 * sin(2 * a + wave), angle, 0, tau)
    ctx.stroke()
  }
  ctx.globalAlpha = 1
  ctx.strokeStyle = '#625b51'
  ctx.lineWidth = 0.85
  ctx.setLineDash([1.6, 4.5])
  ctx.beginPath()
  ctx.ellipse(0, 0, 324, 144, -0.14, 0, tau)
  ctx.stroke()
  ctx.beginPath()
  ctx.ellipse(0, 0, 113, 252, 0.16, 0, tau)
  ctx.stroke()
  ctx.setLineDash([])
  function dot(x: number, y: number, r: number, clay = false) {
    if (!ctx) return
    ctx.beginPath()
    ctx.arc(x, y, r, 0, tau)
    ctx.fillStyle = clay ? '#ba4e28' : '#2c2924'
    ctx.fill()
  }
  ctx.rotate(-0.14)
  for (const t of [0.29, 2.94, 4.65]) {
    const a = t + phase * 0.6 + (morph * tau) / 3
    dot(324 * cos(a), 144 * sin(a), t === 2.94 ? 7 : 5, t === 4.65)
  }
  ctx.rotate(0.3)
  dot(113 * cos(1.44 + phase), 252 * sin(1.44 + phase), 6, true)
  dot(113 * cos(4 + phase), 252 * sin(4 + phase), 4)
}

function tick(now: number) {
  if (!visible || paused.value) return
  const dt = Math.min(60, now - last)
  if (dt >= 32) {
    last = now
    if (!dragging) {
      phase = (phase + dt * 0.00033) % tau
      scrub.value = (phase / tau) * 100
    }
    morph += (target - morph) * 0.105
    tilt += (pointer - tilt) * 0.14
    draw()
  }
  frame = requestAnimationFrame(tick)
}
function resume() {
  cancelAnimationFrame(frame)
  if (visible && !paused.value) frame = requestAnimationFrame(tick)
}
function move(distance: number) {
  if (paused.value) return
  pointer = Math.max(-1, Math.min(1, distance))
}
function change(delta: number) {
  figure.value = (figure.value + delta + names.length) % names.length
  prepare(figure.value)
  target = figure.value
  if (!paused.value && !reduced.matches)
    canvas.value?.animate([{ clipPath: 'inset(0 0 0 100%)' }, { clipPath: 'inset(0)' }], {
      duration: 480,
      easing: 'ease-out',
    })
  if (paused.value) morph = target
  draw()
  resume()
}
function setPaused(value: boolean) {
  paused.value = value
  morph = target
  pointer = tilt
  draw()
  resume()
}
function preference() {
  setPaused(reduced.matches)
}
function scroll() {
  move(window.scrollY / window.innerHeight)
}
onMounted(() => {
  prepare(0)
  const el = canvas.value!
  resize = new ResizeObserver(() => {
    el.width = Math.round(el.clientWidth * Math.min(devicePixelRatio, 2))
    el.height = Math.round(el.width * 0.75)
    draw()
  })
  resize.observe(el)
  observer = new IntersectionObserver(([entry]) => {
    visible = !!entry?.isIntersecting
    resume()
  })
  observer.observe(el)
  reduced.addEventListener('change', preference)
  window.addEventListener('scroll', scroll, { passive: true })
})
onBeforeUnmount(() => {
  cancelAnimationFrame(frame)
  for (const image of plates.values()) {
    image.onload = null
    image.onerror = null
  }
  observer.disconnect()
  resize.disconnect()
  reduced.removeEventListener('change', preference)
  window.removeEventListener('scroll', scroll)
})
</script>

<template>
  <figure class="field-art">
    <canvas
      ref="canvas"
      width="800"
      height="600"
      :aria-label="figure < 2 ? '河谷中的读者，书页化为飞鸟' : '细线环绕形成的知识场'"
      role="img"
      @pointerdown="start"
      @pointermove="track"
      @lostpointercapture="dragging = false"
      @pointerleave="move(0)"
    />
    <figcaption>
      <button class="icon-button" aria-label="上一幅" @click="change(-1)"><ArrowLeft :size="16" /></button>
      <span aria-live="polite">0{{ figure + 1 }} / {{ names[figure] }}</span>
      <button class="icon-button" aria-label="下一幅" @click="change(1)"><ArrowRight :size="16" /></button>
      <input
        type="range"
        :value="scrub"
        min="0"
        max="100"
        step="0.1"
        :style="{ '--progress': scrub + '%' }"
        aria-label="画面进度"
        @input="scrubTo"
      />
      <button class="icon-button" :aria-label="paused ? '播放动画' : '暂停动画'" @click="setPaused(!paused)">
        <component :is="paused ? Play : Pause" :size="15" />
      </button>
    </figcaption>
  </figure>
</template>

<style scoped>
figure {
  margin: 0;
  min-width: 0;
  position: relative;
}
canvas {
  display: block;
  width: 100%;
  aspect-ratio: 4/3;
  border-radius: 14px;
  touch-action: pan-y;
  cursor: grab;
  background: #eee8dd;
}
canvas:active {
  cursor: grabbing;
}
figcaption {
  display: flex;
  align-items: center;
  color: var(--text);
  font: 13px var(--mono);
  gap: 6px;
  margin-top: 10px;
}
figcaption span {
  min-width: 6.7em;
  text-align: center;
}
button {
  border-radius: 50%;
  color: var(--text);
  background: var(--surface-strong);
  flex-shrink: 0;
}
input {
  flex: 1;
  min-width: 24px;
  margin: 0 12px;
  height: 30px;
  appearance: none;
  background: linear-gradient(to right, var(--primary) var(--progress), #cfc7ba var(--progress)) center/100%
    2px no-repeat;
  cursor: ew-resize;
  accent-color: var(--primary);
}
input::-webkit-slider-thumb {
  appearance: none;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--primary);
}
</style>
