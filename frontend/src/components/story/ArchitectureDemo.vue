<script setup lang="ts">
import { ref, computed } from 'vue'
const layers = [
  {
    name: '知识接入',
    nodes: [
      ['采集', 'Celery', '调度抓取任务，交由适配器获取来源页面与附件。'],
      ['解析', 'Parser registry', '清洗、去重，保留文档版本快照。'],
      ['审核', 'Rules + Review', '规则、模型与人工审核决定哪些文档可进入索引。'],
      ['存储', 'PostgreSQL', '保存业务数据、版本与结构化知识。'],
    ],
  },
  {
    name: '检索生成',
    nodes: [
      ['分块', 'Chunking', '按标题结构切分审核通过的文档。'],
      ['召回', 'BM25 + Qdrant', '词法检索与向量检索并行。'],
      ['重排', 'RRF + Rerank', '融合候选段落，记录重排与降级状态。'],
      ['回答', 'RAG', '检查证据是否充分、过时或相互冲突，再生成回答或拒答。'],
    ],
  },
  {
    name: '质量保障',
    nodes: [
      ['记录', 'Trace', '记录查询路径、耗时和用量。'],
      ['溯源', 'Lineage', '沿分块、文档版本与抓取任务回到来源。'],
      ['反馈', 'Feedback', '收集反馈，可将负面反馈转成评测问题。'],
      ['评测', 'Evaluation', '检验召回、引用与拒答表现。'],
    ],
  },
]
const layer = ref(1)
const node = ref(1)
const current = computed(() => layers[layer.value]!.nodes)
function selectLayer(index: number) {
  layer.value = index
  node.value = 0
}
</script>
<template>
  <div class="tools">
    <button
      v-for="(group, i) in layers"
      :key="i"
      class="choice"
      :aria-pressed="layer === i"
      @click="selectLayer(i)"
    >
      {{ group.name }}
    </button>
  </div>
  <div :key="layer" class="steps modules">
    <button v-for="(module, i) in current" :key="i" :aria-pressed="node === i" @click="node = i">
      <span>0{{ i + 1 }}</span
      >{{ module[0] }}
      <svg v-if="i < 3" viewBox="0 0 100 5" preserveAspectRatio="none" aria-hidden="true">
        <path d="M0 2.5H100" stroke="#b8ac98" />
        <path :key="node" class="flow" d="M0 2.5H100" stroke-width="2" />
      </svg>
    </button>
  </div>
  <div class="result" aria-live="polite">
    <div :key="node">
      <strong>{{ current[node]?.[1] }}</strong>
      <p>{{ current[node]?.[2] }}</p>
    </div>
  </div>
</template>
