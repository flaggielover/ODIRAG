<script setup lang="ts">
import { ref } from 'vue'
// EVALUATION.md, Gold run 16. Positions represent counts, not case IDs.
const groups = [
  {
    count: 58,
    name: '有依据，已回答',
    color: '#466356',
    detail: '90 道有依据的问题中，系统回答了 58 道。其中 55 道的回答得到证据支撑。',
  },
  {
    count: 32,
    name: '有依据，误拒答',
    color: '#b34f2e',
    detail: '32 道有依据的问题被拒答。即使检索到了相关文档，也不代表系统能给出回答。',
  },
  {
    count: 10,
    name: '应拒答，已拒答',
    color: '#79644b',
    detail: '10 道应拒答的问题均被正确拒答，没有输出引用或无依据的回答。',
  },
]
const focus = ref(1)
</script>
<template>
  <div class="distribution">
    <div class="dots" aria-hidden="true">
      <template v-for="(group, index) in groups" :key="index">
        <i
          v-for="i in group.count"
          :key="i"
          :class="{ mutedDot: index !== focus }"
          :style="{ background: group.color }"
        />
      </template>
    </div>
    <div>
      <div class="tools">
        <button
          v-for="(group, index) in groups"
          :key="index"
          class="choice"
          :aria-pressed="index === focus"
          @click="focus = index"
        >
          {{ group.name }} · {{ group.count }}
        </button>
      </div>
      <p aria-live="polite">{{ groups[focus]?.detail }}</p>
    </div>
  </div>
</template>
<style scoped>
.distribution {
  display: grid;
  grid-template-columns: 36% 1fr;
  align-items: center;
  gap: 5%;
  margin-top: 26px;
}
.dots {
  display: grid;
  grid-template-columns: repeat(20, 1fr);
  gap: clamp(3px, 0.37vw, 6px);
}
i {
  aspect-ratio: 1;
  border-radius: 50%;
  transition:
    transform 0.32s var(--ease),
    opacity 0.25s;
}
.mutedDot {
  opacity: 0.38;
  transform: scale(0.66);
}
p {
  margin: 14px 0 0;
}
.choice {
  font-size: 14px;
  padding: 8px 12px;
}
@media (max-width: 850px) {
  .distribution {
    grid-template-columns: 1fr;
    gap: 18px;
  }
  .dots {
    max-width: 410px;
  }
  .choice {
    font-size: 13px;
  }
}
</style>
