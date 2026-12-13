<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '@/api/resources'
import type { QueryTrace } from '@/api/types'
import PageHeader from '@/components/PageHeader.vue'
import AsyncState from '@/components/AsyncState.vue'
import JsonPanel from '@/components/JsonPanel.vue'
import MarkdownContent from '@/components/MarkdownContent.vue'
import { useAsyncTask } from '@/composables/useAsync'
import { formatDateTime } from '@/utils/format'
const history = ref<QueryTrace[]>([])
const keyword = ref('')
const matches = computed(() =>
  history.value.filter((t) => t.user_query.toLowerCase().includes(keyword.value.trim().toLowerCase())),
)
const { loading, error, run } = useAsyncTask()
function load() {
  return run(async () => {
    history.value = await api.traces({ limit: 100 })
  })
}
onMounted(load)
</script>
<template>
  <PageHeader title="对话历史" meta="当前权限可见的最近 100 条查询记录">
    <template #actions><RouterLink class="button" to="/chat">开始问答</RouterLink></template>
  </PageHeader>
  <input v-model="keyword" class="input" type="search" placeholder="搜索历史问题" aria-label="搜索历史问题" />
  <AsyncState
    :loading="loading"
    :error="error"
    :empty="!matches.length"
    empty-text="没有匹配的查询记录"
    @retry="load"
  >
    <details v-for="row in matches" :key="row.trace_id" class="panel">
      <summary>
        {{ row.user_query
        }}<small
          >{{ formatDateTime(row.created_at) }} · {{ row.query_type }} ·
          {{ row.refusal ? '拒答' : (row.outcome ?? '—') }}</small
        >
      </summary>
      <MarkdownContent v-if="row.answer" :content="row.answer" :allowed-links="[]" />
      <p v-else>没有回答正文</p>
      <JsonPanel v-if="row.citations_json.length" label="引用记录" :value="row.citations_json" />
    </details>
  </AsyncState>
</template>
<style scoped>
input {
  max-width: 32rem;
  margin-bottom: 24px;
}
details {
  padding: 20px;
  overflow-wrap: anywhere;
}
summary {
  cursor: pointer;
  font-weight: 500;
}
small {
  display: block;
  color: var(--text-muted);
  margin: 8px 0 0 20px;
  font-weight: 400;
}
details[open] summary {
  border-bottom: var(--rule);
  margin-bottom: 16px;
  padding-bottom: 14px;
}
</style>
