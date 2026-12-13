<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { auth } from '@/auth/state'
import { api } from '@/api/resources'
import type { QueryTrace } from '@/api/types'
import { formatDateTime } from '@/utils/format'
import { useAsyncTask } from '@/composables/useAsync'
import PageHeader from '@/components/PageHeader.vue'
import AsyncState from '@/components/AsyncState.vue'
import JsonPanel from '@/components/JsonPanel.vue'
const { loading, error, run } = useAsyncTask()
const trace = ref<QueryTrace>()
const compact = ref(document.documentElement.classList.contains('compact'))
function density() {
  document.documentElement.classList.toggle('compact', compact.value)
}
function load() {
  return run(async () => {
    trace.value = (await api.traces({ limit: 1 }))[0]
  })
}
onMounted(load)
</script>
<template>
  <PageHeader title="设置与模型" meta="当前账户与工作台偏好" />
  <div class="content-grid">
    <section class="panel">
      <header class="panel-header"><h2>账户与显示</h2></header>
      <div class="panel-body stack-list">
        <div class="list-row">
          用户名<strong>{{ auth.state.user?.username }}</strong>
        </div>
        <div class="list-row">
          账户类型<strong>{{ auth.state.user?.is_superuser ? '超级管理员' : '普通用户' }}</strong>
        </div>
        <label class="list-row"
          >紧凑表格（本次访问）<input v-model="compact" type="checkbox" @change="density"
        /></label>
      </div>
    </section>
    <section class="panel">
      <header class="panel-header"><h2>模型配置 · 只读</h2></header>
      <div class="panel-body">
        <p class="muted">显示最近一次查询使用的配置。模型由服务端管理。</p>
        <AsyncState
          :loading="loading"
          :error="error"
          :empty="!trace"
          empty-text="暂无可用查询记录"
          @retry="load"
        >
          <div v-if="trace" class="stack-list">
            <div class="list-row">
              查询时间<strong>{{ formatDateTime(trace.created_at) }}</strong>
            </div>
            <div class="list-row">
              回答模型<strong>{{ trace.model_name || '未记录' }}</strong>
            </div>
            <div class="list-row">
              Prompt 版本<strong>{{ trace.prompt_version || '未记录' }}</strong>
            </div>
            <JsonPanel label="重排元数据" :value="trace.rerank_metadata_json" />
          </div>
        </AsyncState>
      </div>
    </section>
  </div>
</template>
