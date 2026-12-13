<script setup lang="ts">
import { computed, ref } from 'vue'
const props = defineProps<{
  versions: { version: number; content: string; start?: string }[]
  initialRight?: number
}>()
const right = props.initialRight ?? 1
const selected = ref([right === 0 ? 1 : right - 1, right])
const sync = ref(true)
const panes = ref<HTMLElement[]>([])
const lines = computed(() =>
  selected.value.map((index) => props.versions[index]?.content.split(/\r?\n/) ?? []),
)
const sets = computed(() => lines.value.map((text) => new Set(text)))
function scroll(source: HTMLElement) {
  if (!sync.value) return
  const other = panes.value.find((el) => el !== source)
  if (!other) return
  const ratio = source.scrollTop / Math.max(1, source.scrollHeight - source.clientHeight)
  const offset = ratio * (other.scrollHeight - other.clientHeight)
  if (Math.abs(other.scrollTop - offset) > 1) other.scrollTop = offset
}
</script>
<template>
  <section class="compare">
    <header>
      仅在单侧出现的段落已标出<label><input v-model="sync" type="checkbox" />同步滚动</label>
    </header>
    <div v-for="(text, side) in lines" :key="side">
      <select v-model="selected[side]" class="select" :aria-label="side ? '右侧版本' : '左侧版本'">
        <option v-for="(item, i) in versions" :key="item.version" :value="i">
          版本 {{ item.version
          }}{{ item.start === undefined ? '' : item.start ? ' · ' + item.start.slice(0, 4) : ' · 草案' }}
        </option>
      </select>
      <article ref="panes" tabindex="0" @scroll="scroll($event.target as HTMLElement)">
        <p v-for="(line, i) in text" :key="i" :class="{ diff: !sets[1 - side]?.has(line) }">{{ line }}</p>
        <span v-if="!text.join('')" class="muted">版本正文为空</span>
      </article>
    </div>
  </section>
</template>
<style scoped>
.compare {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  padding: var(--inset);
  background: var(--surface);
  border: var(--rule);
  border-radius: var(--radius);
}
header {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  grid-column: 1/-1;
  color: var(--text-muted);
  font-size: 14px;
}
article {
  height: 255px;
  overflow: auto;
  font-size: 15px;
  line-height: 1.9;
  overscroll-behavior: contain;
  margin-top: 10px;
}
p {
  padding: 8px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  margin: 0;
}
.diff {
  background: var(--primary-soft);
  border-left: 3px solid var(--clay);
}
.compare > div:last-child .diff {
  background: var(--green-soft);
  border-color: var(--sage);
}
@media (max-width: 600px) {
  .compare {
    padding: 10px;
    gap: 8px;
  }
  article {
    font-size: 14px;
  }
}
</style>
