<script setup lang="ts">
import { ArrowDownRight } from '@lucide/vue'
defineEmits<{ visit: [index: number] }>()
const chapters = [
  ['证据追溯', '定位原文段落', '#edb194'],
  ['政策时间轴', '拖动日期查效力', '#ebd28d'],
  ['知识图谱', '展开关联条款', '#a6c6b6'],
  ['版本对照', '并排检查修订', '#bcc8dc'],
]
</script>
<template>
  <nav aria-label="交互演示目录" class="chapters">
    <a
      v-for="([title, detail, color], i) in chapters"
      :key="title"
      href="#explore"
      @click="$emit('visit', i)"
    >
      <svg viewBox="0 0 100 88" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true">
        <rect x="0" y="0" width="100" height="88" rx="8" stroke="none" :fill="color" />
        <g v-if="i === 0" transform="rotate(-10 50 44)">
          <path d="M24 16h41v55H24Z" fill="#fff4da" />
          <path v-for="n in 8" :key="n" :d="'M30 ' + (17 + n * 6) + 'h' + (n % 3 ? 29 : 18)" />
          <g class="lens">
            <path d="m64 53 15 18" stroke-width="5" />
            <circle cx="55" cy="42" r="15" fill="#fff4da" stroke-width="3" />
            <path d="M44 37h22m-25 6h28m-23 6h18" stroke-width="2.4" />
          </g>
        </g>
        <g v-if="i === 1">
          <circle cx="50" cy="44" r="29" fill="#fdf1cf" />
          <path
            v-for="n in 36"
            :key="n"
            :transform="'rotate(' + n * 10 + ' 50 44)'"
            :d="n % 3 ? 'M50 17v3' : 'M50 17v7'"
          />
          <path d="M50 44 35 36" stroke-width="3" />
          <path class="hand" d="M50 44 60 27" stroke-width="2.5" />
          <circle cx="50" cy="44" r="3" fill="currentColor" />
        </g>
        <g v-if="i === 2" class="orbit" transform-origin="50 44">
          <ellipse
            v-for="n in 3"
            :key="n"
            :transform="'rotate(' + n * 60 + ' 50 44)'"
            cx="50"
            cy="44"
            rx="36"
            ry="14"
          />
          <circle cx="50" cy="44" r="7" fill="#f9ebc3" />
          <path
            d="M14 44a4 4 0 1 1 8 0a4 4 0 1 1-8 0M64 14a4 4 0 1 1 8 0a4 4 0 1 1-8 0M61 76a4 4 0 1 1 8 0a4 4 0 1 1-8 0"
            fill="currentColor"
          />
        </g>
        <g v-if="i === 3">
          <g v-for="n in 6" :key="n" :style="{ '--leaf': n - 3.5 }" class="leaf">
            <path d="M31 19H66V68H31Z" :fill="n === 6 ? '#fff4da' : '#bdcce5'" />
            <path d="M37 27H60M37 33H56M37 42H60M37 48H60M37 54H51" />
          </g>
        </g>
      </svg>
      <span
        >{{ title }}<small>{{ detail }}</small></span
      >
      <ArrowDownRight :size="17" />
    </a>
  </nav>
</template>
<style scoped>
.chapters {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  border-block: var(--rule);
  padding-block: 22px;
  gap: clamp(16px, 2.8vw, 54px);
}
.chapters a {
  display: flex;
  align-items: center;
  gap: clamp(12px, 1.2vw, 22px);
  font-size: clamp(16px, 1.3vw, 21px);
  font-weight: 550;
  letter-spacing: -0.02em;
}
.chapters a > svg:first-child {
  width: 31%;
  max-width: 107px;
  flex-shrink: 0;
}
.chapters small {
  display: block;
  font-weight: 400;
  font-size: 14px;
  margin-top: 3px;
}
.chapters a > svg:last-child {
  margin-left: auto;
  align-self: flex-start;
}
.chapters a:hover {
  color: var(--primary);
}
.leaf {
  transform-origin: 48px 65px;
  transform: rotate(calc(7deg * var(--leaf)));
}
.hand,
.orbit {
  transform-origin: 50px 44px;
}
@media (prefers-reduced-motion: no-preference) {
  .chapters :is(.hand, .lens, .leaf, .orbit) {
    transition: transform 0.65s var(--ease);
  }
  a:is(:hover, :focus-visible) .lens {
    transform: translate(-12px, -8px);
  }
  a:is(:hover, :focus-visible) .hand {
    transform: rotate(195deg);
  }
  a:is(:hover, :focus-visible) .leaf {
    transform: rotate(calc(16deg * var(--leaf)));
  }
  a:is(:hover, :focus-visible) .orbit {
    transform: rotate(125deg);
  }
}
@media (max-width: 1050px) {
  .chapters a > svg:last-child {
    display: none;
  }
}
@media (max-width: 860px) {
  .chapters {
    grid-template-columns: 1fr 1fr;
  }
  .chapters a > svg:first-child {
    max-width: 75px;
  }
}
@media (max-width: 550px) {
  .chapters {
    gap: 14px 10px;
    padding-block: 17px;
  }
  .chapters a {
    font-size: 15px;
    gap: 8px;
  }
  .chapters small {
    font-size: 12px;
    margin: 0;
  }
}
@media (max-width: 367px) {
  .chapters small {
    display: none;
  }
}
</style>
