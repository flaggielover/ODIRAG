<script setup lang="ts">
import { ArrowLeft, ArrowRight, Pause, Play } from '@lucide/vue'
import { onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps<{ still?: boolean }>()
const canvas = ref<HTMLCanvasElement>()
const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')
const paused = ref(reduced.matches)
const figure = ref(0)
const names = ['知识场', '证据链', '语义流']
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
  const scale = ctx.canvas.width / 640
  ctx.setTransform(scale, 0, 0, scale, 0, 0)
  ctx.clearRect(0, 0, 640, 560)
  ctx.translate(320, 280)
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
  if (!visible || props.still || paused.value) return
  const dt = Math.min(60, now - last)
  if (dt >= 32) {
    last = now
    if (!paused.value) phase += dt * 0.00019
    morph += (target - morph) * 0.105
    tilt += (pointer - tilt) * 0.14
    draw()
  }
  if (!paused.value || Math.abs(target - morph) > 0.001 || Math.abs(pointer - tilt) > 0.001)
    frame = requestAnimationFrame(tick)
}
function resume() {
  cancelAnimationFrame(frame)
  if (visible && !props.still) frame = requestAnimationFrame(tick)
}
function move(distance: number) {
  if (paused.value || props.still) return
  pointer = Math.max(-1, Math.min(1, distance))
}
function change(delta: number) {
  figure.value = (figure.value + delta + names.length) % names.length
  target += delta
  if (paused.value) {
    morph = target
    draw()
  } else resume()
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
  const el = canvas.value!
  resize = new ResizeObserver(() => {
    el.width = Math.round(el.clientWidth * Math.min(devicePixelRatio, 2))
    el.height = Math.round((el.width * 560) / 640)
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
      width="640"
      height="560"
      aria-label="细线环绕形成的知识场"
      role="img"
      @pointermove="move(($event.offsetX / canvas!.clientWidth - 0.5) * 2)"
      @pointerleave="move(0)"
    />
    <figcaption v-if="!still">
      <span aria-live="polite">FIG. 0{{ figure + 1 }} &nbsp; / &nbsp; {{ names[figure] }}</span>
      <button class="icon-button" aria-label="上一幅" @click="change(-1)"><ArrowLeft :size="16" /></button>
      <button class="icon-button" :aria-label="paused ? '播放动画' : '暂停动画'" @click="setPaused(!paused)">
        <component :is="paused ? Play : Pause" :size="14" />
      </button>
      <button class="icon-button" aria-label="下一幅" @click="change(1)"><ArrowRight :size="16" /></button>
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
  aspect-ratio: 8/7;
}
figcaption {
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--text-muted);
  font: 12px var(--mono);
  gap: 6px;
  margin-top: 8px;
}
figcaption span {
  margin-right: 14px;
  letter-spacing: 1px;
}
button {
  border: 1px solid #c7bfb2;
  border-radius: 50%;
  color: var(--text);
}
</style>
