<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ChevronLeft, ChevronRight } from '@lucide/vue'
import { api } from '@/api/resources'
import type { DocumentDetail, DocumentSummary } from '@/api/types'
import AsyncState from './AsyncState.vue'
import MarkdownContent from './MarkdownContent.vue'
import { useAsyncTask } from '@/composables/useAsync'

const props = defineProps<{ documents: DocumentSummary[] }>()
const index = ref(0)
const current = computed(() => props.documents[index.value]!)
const detail = ref<DocumentDetail>()
const { loading, error, run } = useAsyncTask()
function load() {
  const id = current.value.id
  return run(async () => {
    detail.value = await api.document(id)
  })
}
watch(current, load, { immediate: true })
</script>
<template>
  <section class="panel reader" aria-label="连续阅读">
    <header class="panel-header">
      <button class="icon-button" aria-label="上一篇" :disabled="loading || index === 0" @click="index--">
        <ChevronLeft :size="18" />
      </button>
      <label
        >第 {{ index + 1 }} / {{ documents.length }} 篇
        <select class="select" v-model="index" :disabled="loading" aria-label="切换文档">
          <option v-for="(doc, i) in documents" :key="doc.id" :value="i">{{ doc.title }}</option>
        </select>
      </label>
      <button
        class="icon-button"
        aria-label="下一篇"
        :disabled="loading || index === documents.length - 1"
        @click="index++"
      >
        <ChevronRight :size="18" />
      </button>
    </header>
    <AsyncState :loading="loading" :error="error" @retry="load">
      <article v-if="detail" :key="detail.id" tabindex="0" :aria-label="detail.title">
        <div class="byline">
          {{
            [detail.issuing_authority, detail.publish_date, 'v' + detail.version].filter(Boolean).join(' · ')
          }}
        </div>
        <h2>{{ detail.title }}</h2>
        <RouterLink :to="'/documents/' + detail.id">查看文档详情与历史版本 ↗</RouterLink>
        <MarkdownContent v-if="detail.content" :content="detail.content" />
        <p v-else>暂无规范化正文。</p>
      </article>
    </AsyncState>
  </section>
</template>
<style scoped>
.reader header {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: 12px;
}
label {
  display: flex;
  align-items: center;
  gap: 12px;
  white-space: nowrap;
  min-width: 0;
  font-size: 14px;
}
select {
  min-width: 0;
  max-width: 560px;
}
article {
  max-width: 840px;
  margin: auto;
  padding: clamp(18px, 3vw, 44px);
  line-height: 1.9;
  max-height: 65vh;
  overflow: auto;
  outline-offset: -3px;
}
.byline {
  color: var(--text-muted);
  font-size: 14px;
}
h2 {
  font: 600 clamp(22px, 2.4vw, 32px)/1.45 var(--serif);
  margin: 12px 0;
}
article a {
  display: inline-block;
  font-size: 14px;
  margin-bottom: 24px;
  text-underline-offset: 4px;
}
@media (max-width: 670px) {
  .reader header {
    padding: 12px 6px;
    gap: 6px;
  }
  label {
    flex-direction: column;
    gap: 4px;
  }
}
@media (prefers-reduced-motion: no-preference) {
  article {
    animation: arrive 0.36s var(--ease);
  }
}
</style>
