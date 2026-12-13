<script setup lang="ts">
import { computed } from 'vue'
import type { MetricsResponse } from '@/api/types'
import { formatNumber } from '@/utils/format'
const props = defineProps<{ metrics: MetricsResponse; active: number; alerts: string[] }>()
const detail = computed(() => {
  const { crawler, rag, knowledge } = props.metrics
  return [
    {
      name: '文档索引',
      total: knowledge.document_count,
      count: knowledge.indexed_count,
      unit: '已索引',
      link: '/documents',
      cta: '查看文档',
    },
    {
      name: '最近 ' + crawler.window_hours + ' 小时的抓取',
      total: crawler.fetched_count,
      count: crawler.success_count,
      unit: '成功',
      link: '/crawl-tasks',
      cta: '检查任务',
    },
    {
      name: '最近 ' + rag.window_hours + ' 小时的问答',
      total: rag.query_count,
      count: rag.refusal_count,
      unit: '拒答',
      link: '/history',
      cta: '查看对话历史',
    },
    {
      name: '未解决告警',
      total: props.alerts.length,
      count: props.alerts.filter((s) => s === 'critical').length,
      unit: '严重',
      link: '/monitoring',
      cta: '检查依赖',
    },
  ][props.active]!
})
</script>
<template>
  <div class="summary-strip" aria-live="polite">
    <strong>{{ detail.name }}</strong>
    <div class="bar" aria-hidden="true">
      <div
        :key="active"
        :style="{ width: (detail.total ? Math.min(100, (100 * detail.count) / detail.total) : 0) + '%' }"
      ></div>
    </div>
    <span>{{
      detail.total
        ? formatNumber(detail.count) + ' / ' + formatNumber(detail.total) + ' ' + detail.unit
        : '暂无记录'
    }}</span>
    <RouterLink :to="detail.link">{{ detail.cta }} ↗</RouterLink>
  </div>
</template>
<style scoped>
.summary-strip {
  background: #e6e9dd;
  padding: 16px 20px;
  display: flex;
  align-items: center;
  gap: 20px;
  flex-wrap: wrap;
  font-size: 14px;
  border-radius: 0 0 var(--radius) var(--radius);
  margin-bottom: 20px;
}
.bar {
  flex: 1;
  height: 10px;
  min-width: 90px;
  background: #ccd2c2;
  border-radius: 8px;
  overflow: hidden;
}
.bar div {
  height: 100%;
  background: #516550;
  border-radius: inherit;
  transform-origin: left;
}
a {
  color: var(--text);
  margin-left: auto;
  text-underline-offset: 4px;
}
@media (prefers-reduced-motion: no-preference) {
  .bar div {
    animation: grow 0.6s var(--ease);
  }
  @keyframes grow {
    from {
      transform: scaleX(0);
    }
  }
}
@media (max-width: 660px) {
  .summary-strip {
    padding: 12px;
    gap: 10px;
    font-size: 13px;
  }
  .bar {
    order: 3;
    flex-basis: 100%;
  }
}
</style>
