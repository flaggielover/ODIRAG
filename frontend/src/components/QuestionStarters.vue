<script setup lang="ts">
import { BookOpen, ArrowUpLeft, CalendarDays, ListChecks, ScanText } from '@lucide/vue'
import { onMounted, ref } from 'vue'
import type { DocumentSummary } from '@/api/types'
import { api } from '@/api/resources'
import { useAsyncTask } from '@/composables/useAsync'

defineEmits<{ draft: [query: string] }>()
const suggestions = [
  { label: '梳理要点', icon: ListChecks, ask: '有哪些主要措施？请列出要点和对应条款。' },
  { label: '核对条件', icon: ScanText, ask: '适用于哪些对象？请引用关于适用条件的原文。' },
  { label: '查找日期', icon: CalendarDays, ask: '何时开始施行？请指出日期的依据。' },
]
const selected = ref(0)
const docs = ref<DocumentSummary[]>([])
const { loading, error, run } = useAsyncTask()
function load() {
  return run(async () => {
    docs.value = await api.documents({ index_status: 'indexed', final_status: 'approved', limit: 5 })
  })
}
onMounted(load)
</script>
<template>
  <div class="starters">
    <div class="subjects" role="group" aria-label="提问方向">
      <button
        v-for="({ label, icon }, i) in suggestions"
        :key="label"
        type="button"
        :aria-pressed="i === selected"
        @click="selected = i"
      >
        <component :is="icon" :size="16" />{{ label }}
      </button>
    </div>
    <div v-if="loading" role="status">正在读取已索引文档…</div>
    <div v-else-if="error">
      未能加载建议，仍可直接提问。<button class="text-button" @click="load">重试</button>
    </div>
    <div v-else-if="!docs.length">
      暂无已索引的文档。<RouterLink to="/documents">查看文档状态</RouterLink>
    </div>
    <template v-else>
      <small>选择文档生成问题草稿，编辑后发送</small>
      <div :key="selected" class="prompts">
        <div v-for="doc in docs" :key="doc.id" class="prompt">
          <RouterLink :to="'/documents/' + doc.id" :aria-label="'阅读原文 ' + doc.title" title="阅读原文"
            ><BookOpen :size="18"
          /></RouterLink>
          <button @click="$emit('draft', '《' + doc.title + '》' + suggestions[selected]!.ask)">
            <span>《{{ doc.title }}》{{ suggestions[selected]!.ask }}</span>
            <ArrowUpLeft :size="17" />
          </button>
        </div>
      </div>
    </template>
  </div>
</template>
<style scoped>
.starters {
  margin: 14px 12px;
  color: var(--text-muted);
  font-size: 14px;
}
.subjects {
  display: flex;
  justify-content: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 22px;
}
.subjects button,
.prompt button,
.prompt a {
  display: flex;
  align-items: center;
  gap: 8px;
  background: none;
  border: 0;
  cursor: pointer;
  padding: 10px;
}
.subjects button {
  padding: 8px 14px;
  border-radius: 24px;
  border: var(--rule);
}
.subjects button[aria-pressed='true'] {
  background: #292722;
  color: white;
}
.prompt {
  display: flex;
  align-items: center;
  border-bottom: var(--rule);
}
.prompt a {
  color: var(--text-muted);
}
.prompt button {
  flex: 1;
  justify-content: space-between;
  text-align: left;
  color: var(--text);
  line-height: 1.65;
  min-width: 0;
}
.prompt span {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
}
.prompt svg {
  flex-shrink: 0;
}
.prompt a:hover,
.prompt button:hover {
  color: var(--primary);
  background: var(--surface);
  border-radius: 8px;
}
small {
  font-size: 13px;
  display: block;
  margin-bottom: 6px;
}
@media (max-width: 540px) {
  .subjects {
    gap: 4px;
    justify-content: start;
  }
  .subjects button {
    padding: 7px;
    font-size: 13px;
    gap: 4px;
  }
  .subjects svg {
    display: none;
  }
  .prompt a {
    padding: 6px;
  }
  .prompt button {
    padding: 8px 4px;
  }
}
@media (prefers-reduced-motion: no-preference) {
  .prompts {
    animation: arrive 0.3s var(--ease);
  }
}
</style>
