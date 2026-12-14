<script setup lang="ts">
import { BookOpen, ArrowUpLeft, CalendarDays, ListChecks, RefreshCw, ScanText } from '@lucide/vue'
import { computed, onMounted, onUnmounted, ref } from 'vue'
import type { QuestionStarter } from '@/api/types'
import { api } from '@/api/resources'
import ModalDialog from '@/components/ModalDialog.vue'

defineEmits<{ draft: [query: string] }>()
const directions = [
  { key: 'detail', label: '梳理要点', icon: ListChecks },
  { key: 'scope', label: '核对条件', icon: ScanText },
  { key: 'date', label: '查找日期', icon: CalendarDays },
] as const
const selected = ref<QuestionStarter['direction']>('detail')
const items = ref<QuestionStarter[]>([])
const pending = ref(true)
const loading = ref(false)
const error = ref(false)
const preview = ref<QuestionStarter>()
const offset = ref(0)
const visible = computed(() => {
  const group = items.value.filter(item => item.direction === selected.value)
  const start = offset.value % (group.length || 1)
  return [...group.slice(start), ...group.slice(0, start)].slice(0, 5)
})
let timer: ReturnType<typeof setTimeout>
let controller: AbortController | undefined
let chosen = false
let interval = 500

function choose(direction: QuestionStarter['direction']) {
  chosen = true
  selected.value = direction
  offset.value = 0
}

async function load(rotate = false) {
  if (loading.value || document.hidden) return
  clearTimeout(timer)
  const current = new AbortController()
  controller = current
  loading.value = true
  try {
    const page = await api.starters(current.signal)
    if (current.signal.aborted) return
    items.value = page.items
    pending.value = page.pending
    error.value = false
    if (rotate) offset.value++
    if (!chosen && !visible.value.length && page.items[0]) selected.value = page.items[0].direction
    if (preview.value) {
      const opened = preview.value
      preview.value = items.value.find(item =>
        item.chunk_id === opened.chunk_id && item.version === opened.version && item.quote === opened.quote,
      )
    }
  } catch {
    if (current.signal.aborted) return
    items.value = []
    preview.value = undefined
    pending.value = false
    error.value = true
  } finally {
    loading.value = false
    if (!current.signal.aborted) {
      timer = setTimeout(() => load(), pending.value ? interval : 60000)
      interval = pending.value ? Math.min(interval * 2, 5000) : 500
    }
  }
}

function refreshOnReturn() {
  if (!document.hidden) void load()
}
onMounted(() => {
  document.addEventListener('visibilitychange', refreshOnReturn)
  void load()
})
onUnmounted(() => {
  clearTimeout(timer)
  controller?.abort()
  document.removeEventListener('visibilitychange', refreshOnReturn)
})
</script>
<template>
  <section class="starters" aria-label="推荐问题">
    <div class="subjects" role="group" aria-label="提问方向">
      <button
        v-for="{ key, label, icon } in directions"
        :key="key"
        type="button"
        :aria-pressed="key === selected"
        @click="choose(key)"
      >
        <component :is="icon" :size="16" aria-hidden="true" />{{ label }}
      </button>
    </div>
    <div class="starter-tools">
      <small role="status">
        <template v-if="error">暂时无法读取推荐，仍可直接提问。</template>
        <template v-else-if="visible.length">选择问题填入草稿，编辑后发送</template>
        <template v-else-if="pending">正在核对原文和引用…</template>
        <template v-else-if="items.length">这个方向暂无可核实的问题，试试其他方向。</template>
        <template v-else>暂无可核实的推荐问题。你可以直接提问或<RouterLink to="/documents">查看文档状态</RouterLink>。</template>
      </small>
      <button type="button" class="text-button" :aria-disabled="loading" @click="load(true)">
        <RefreshCw :size="14" aria-hidden="true" />{{ error ? '重试' : '刷新推荐' }}
      </button>
    </div>
    <div :key="selected" class="prompts" :aria-busy="pending">
      <div v-for="item in visible" :key="item.chunk_id" class="prompt">
        <button
          type="button" class="preview" :aria-label="'预览原文 ' + item.title"
          title="预览原文" aria-haspopup="dialog" @click="preview = item"
        >
          <BookOpen :size="18" aria-hidden="true" />
        </button>
        <button type="button" class="draft" @click="$emit('draft', item.query)">
          <span>{{ item.query }}</span><ArrowUpLeft :size="17" aria-hidden="true" />
        </button>
      </div>
    </div>
    <ModalDialog :open="!!preview" :title="preview?.title ?? '原文预览'" @close="preview = undefined">
      <template v-if="preview">
        <small>原文节选 · 版本 {{ preview.version }}</small>
        <blockquote>{{ preview.quote }}</blockquote>
        <RouterLink :to="'/documents/' + preview.document_id">阅读全文</RouterLink>
      </template>
    </ModalDialog>
  </section>
</template>
<style scoped>
.starters {
  margin: 14px 12px;
  color: var(--text-muted);
  font-size: 14px;
}
.starter-tools { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin-bottom: 6px; }
.starter-tools button { flex-shrink: 0; font-size: 13px; }
blockquote { margin: 16px 0; padding-left: 16px; border-left: 2px solid var(--primary); line-height: 1.8; }
.subjects {
  display: flex;
  justify-content: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 22px;
}
.subjects button,
.prompt button {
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
.prompt .preview {
  color: var(--text-muted);
}
.prompt .draft {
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
  .prompt .preview {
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
