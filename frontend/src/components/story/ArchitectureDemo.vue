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
  <div class="map">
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
        <span>
          <svg
            viewBox="0 0 64 64"
            width="48"
            height="48"
            fill="none"
            stroke="currentColor"
            stroke-width="1.4"
            aria-hidden="true"
          >
            <g v-if="i === 0">
              <path v-for="n in 5" :key="n" :d="'M10 ' + (11 + 6 * n) + 'l22 -9 22 9 -22 9Z'" />
            </g>
            <g v-else-if="i === 1">
              <ellipse
                v-for="n in 9"
                :key="n"
                :transform="'rotate(' + n * 20 + ' 32 32)'"
                cx="32"
                cy="32"
                rx="22"
                ry="10"
              />
            </g>
            <g v-else-if="i === 2">
              <path
                v-for="n in 7"
                :key="n"
                :d="
                  'M10 ' + (8 + 6 * n) + ' C35 ' + (8 + 6 * n) + ' 29 ' + (56 - 6 * n) + ' 54 ' + (56 - 6 * n)
                "
              />
            </g>
            <g v-else>
              <circle v-for="n in 6" :key="n" :r="3 * n + 1" :cx="24 + n * 1.7" cy="32" />
            </g>
          </svg> </span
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
  </div>
</template>
<style scoped>
.map {
  padding: 24px;
  background: #233934;
  color: #faf6e8;
  border-radius: 14px;
}
.map .choice {
  color: #fff9ed;
  border-color: #8aa197;
}
.map .choice[aria-pressed='true'] {
  background: #f9f3e4;
  color: #233934;
}
.map .modules button {
  color: #fff9ed;
}
.map .modules span {
  background: transparent;
  border: 1px solid #91a69c;
  border-radius: 50%;
  width: 72px;
}
.map .modules button[aria-pressed='true'] span {
  background: #efaa83;
  border-color: #efaa83;
  color: #242922;
}
.modules button > svg {
  left: calc(50% + 36px);
  width: calc(100% - 72px);
  top: 34px;
}
.flow {
  stroke: #f5c29e;
  stroke-width: 3;
}
.map .result {
  color: #fff9ed;
  border: 0;
  background: #344d47;
  padding: 14px 20px;
}
.map .result p {
  color: #f0ebdc;
  margin-top: 3px;
  font-size: 14px;
}
.map .result strong {
  font: 500 23px var(--serif);
}
.map :focus-visible {
  outline-color: white;
}
@media (max-width: 600px) {
  .map {
    padding: 16px 10px;
  }
  .map .choice {
    font-size: 13px;
    padding: 7px 9px;
  }
  .map .tools {
    gap: 4px;
    justify-content: center;
  }
  .map .modules span {
    width: 49px;
  }
  .modules span svg {
    width: 38px;
  }
  .modules button > svg {
    left: calc(50% + 24px);
    width: calc(100% - 48px);
    top: 22px;
  }
}
@media (prefers-reduced-motion: no-preference) {
  .modules button span svg {
    transition: transform 0.5s var(--ease);
  }
  .modules button:hover span svg {
    transform: rotate(-18deg);
  }
}
</style>
