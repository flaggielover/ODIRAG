<script setup lang="ts">
import { ArrowDown, ArrowUpRight, Menu, X, ArrowRight, Search } from '@lucide/vue'
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { auth } from '@/auth/state'
import Wordmark from '@/components/Wordmark.vue'
import QualityBreakdown from '@/components/story/QualityBreakdown.vue'
import ChapterIndex from '@/components/story/ChapterIndex.vue'
import FieldArt from '@/components/FieldArt.vue'
import PipelineDemo from '@/components/story/PipelineDemo.vue'
import ArchitectureDemo from '@/components/story/ArchitectureDemo.vue'
import EvidenceDemo from '@/components/story/EvidenceDemo.vue'
import KnowledgeGraph from '@/components/story/KnowledgeGraph.vue'
import PolicyDemo from '@/components/story/PolicyDemo.vue'
import VersionCompare from '@/components/VersionCompare.vue'
import { policies } from '@/components/story/sample'
import '@/styles/story.css'

const tab = ref(0)
const edition = ref(2)
function applyEdition(value: number) {
  edition.value = value
  tab.value = 0
}
const entries = [
  { path: '/chat', name: '智能问答' },
  { path: '/documents', name: '知识库文档' },
  { path: '/crawl-tasks', name: '抓取任务' },
  { path: '/evaluations', name: '质量评估' },
  { path: '/monitoring', name: '系统监控' },
]

defineEmits<{ commands: [] }>()
const menu = ref(false)
const links = [
  ['product', '产品概览'],
  ['pipeline', '工作原理'],
  ['explore', '交互体验'],
  ['architecture', '系统架构'],
  ['quality', '工程质量'],
]
const active = ref('product')
let observer: IntersectionObserver
onMounted(() => {
  observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) if (entry.isIntersecting) active.value = entry.target.id
    },
    { rootMargin: '-15% 0px -55% 0px' },
  )
  document.querySelectorAll('.story section[id]').forEach((el) => observer.observe(el))
})
onBeforeUnmount(() => observer.disconnect())
</script>
<template>
  <div class="story" @keydown.esc="menu = false">
    <header class="mast">
      <div class="wrap">
        <Wordmark />
        <nav :class="{ open: menu }" aria-label="产品导航">
          <a
            v-for="[anchor, name] in links"
            :key="anchor"
            :href="'#' + anchor"
            :aria-current="active === anchor ? 'location' : undefined"
            @click="menu = false"
            >{{ name }}</a
          >
        </nav>
        <button aria-label="搜索命令" class="shortcut" @click="$emit('commands')">
          <Search :size="16" /><kbd>⌘ K</kbd>
        </button>
        <RouterLink view-transition :to="auth.authenticated.value ? '/' : '/login'" class="launch"
          >进入工作台 <ArrowUpRight :size="17"
        /></RouterLink>
        <button
          class="icon-button nav-toggle"
          aria-label="产品菜单"
          :aria-expanded="menu"
          @click="menu = !menu"
        >
          <component :is="menu ? X : Menu" :size="20" />
        </button>
      </div>
    </header>
    <main>
      <section id="product" class="wrap hero">
        <div>
          <div class="eyebrow" lang="en">Human-centered Intelligence</div>
          <h1 lang="en">
            Beyond answers.<br />
            Towards <br /><em>understanding.</em>
          </h1>
          <p>用 ODIRAG 检索企业知识。追溯回答的每一处引用，<br />核对原文、版本与生效时间。</p>
          <div class="actions">
            <RouterLink view-transition class="launch" to="/chat"
              >开始问答 <ArrowRight :size="18"
            /></RouterLink>
            <a class="launch outline" href="#pipeline">试算研发补助 <ArrowDown :size="17" /></a>
          </div>
        </div>
        <FieldArt />
      </section>
      <ChapterIndex class="wrap" @visit="tab = $event" />
      <section id="pipeline" class="wrap chapter">
        <div class="track">
          <div class="eyebrow">01 / How it works</div>
          <h2>从问题到答案</h2>
          <div class="demo-label">交互演示 · 合成数据</div>
          <PipelineDemo v-model:edition="edition" @evidence="tab = 0" />
        </div>
      </section>
      <div class="studio">
        <section id="explore" class="wrap chapter">
          <div class="eyebrow">02 / Evidence lab</div>
          <h2>从结论回到原文</h2>
          <div class="demo-label">合成数据 · 点击引用或切换视图核验政策</div>
          <div class="tools switcher">
            <button
              v-for="(name, i) in ['证据追溯', '政策时间轴', '知识图谱', '版本对照']"
              :key="i"
              class="choice"
              :aria-pressed="tab === i"
              @click="tab = i"
            >
              {{ name }}
            </button>
          </div>
          <div :key="tab" class="exhibit">
            <EvidenceDemo v-if="tab === 0" v-model:edition="edition" />
            <PolicyDemo v-else-if="tab === 1" :edition="edition" @apply="applyEdition" />
            <KnowledgeGraph v-else-if="tab === 2" :edition="edition" />
            <VersionCompare v-else :versions="policies" :initial-right="edition" />
          </div>
        </section>
      </div>
      <section id="architecture" class="wrap chapter architecture">
        <div>
          <div class="eyebrow">03 / Architecture</div>
          <h2>知识如何流动</h2>
          <p>从来源采集到质量评测，逐层查看每个模块如何处理同一份知识。</p>
          <a
            class="text-button"
            href="https://github.com/flaggielover/ODIRAG/blob/883016d6b1d4a5bfc6521054481f223e0bb651e5/ARCHITECTURE.md"
            >阅读架构文档 <ArrowUpRight :size="16"
          /></a>
        </div>
        <div><ArchitectureDemo /></div>
      </section>
      <section id="quality" class="wrap chapter">
        <div class="eyebrow">04 / Engineering quality</div>
        <h2>用评测检验回答</h2>
        <p>2026 年 8 月 15 日 · Gold 第 16 次评测 · 100 道人工核验问题</p>
        <QualityBreakdown />
        <div class="figures">
          <div><strong>88.5%</strong>召回率 Recall@5</div>
          <div><strong>28.81%</strong>分块引用精确率</div>
          <div><strong>58 / 90</strong>有依据问题获答数</div>
          <div><strong>0</strong>执行错误</div>
        </div>
        <p>本轮未通过质量门槛。数据来自嵌入模型迁移前的历史评测。</p>
        <a
          class="text-button"
          href="https://github.com/flaggielover/ODIRAG/blob/883016d6b1d4a5bfc6521054481f223e0bb651e5/EVALUATION.md"
          >查看指标定义与完整报告 <ArrowUpRight :size="16"
        /></a>
      </section>
    </main>
    <footer>
      <div class="wrap">
        <h2 lang="en">Built for knowledge.<br /><em>Grounded in evidence.</em></h2>
        <div class="tools">
          <RouterLink v-for="item in entries" :key="item.path" :to="item.path"
            >{{ item.name }} <ArrowUpRight :size="16"
          /></RouterLink>
        </div>
      </div>
    </footer>
  </div>
</template>
