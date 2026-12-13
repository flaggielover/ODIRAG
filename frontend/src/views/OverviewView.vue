<script setup lang="ts">
import { ArrowDown, ArrowUpRight, Menu, X, ArrowRight, Search } from '@lucide/vue'
import { ref } from 'vue'
import { auth } from '@/auth/state'
import Wordmark from '@/components/Wordmark.vue'
import FieldArt from '@/components/FieldArt.vue'
import '@/styles/story.css'

const menu = ref(false)
const links = [
  ['product','产品概览'],['pipeline','工作原理'],['explore','交互体验'],['architecture','系统架构'],['quality','工程质量']
]
</script>
<template>
  <div class="story" @keydown.esc="menu=false">
    <header class="mast">
      <div class="wrap">
        <Wordmark />
        <nav :class="{open:menu}" aria-label="产品导航">
          <a v-for="[anchor,name] in links" :key="anchor" :href="'#'+anchor" @click="menu=false">{{ name }}</a>
        </nav>
        <button aria-label="搜索命令" class="shortcut" @click="$emit('commands')"><Search :size="16" /><kbd>⌘ K</kbd></button>
        <RouterLink view-transition :to="auth.authenticated.value ? '/' : '/login'" class="launch">进入工作台 <ArrowUpRight :size="17"/></RouterLink>
        <button class="icon-button nav-toggle" aria-label="产品菜单" :aria-expanded="menu" @click="menu=!menu"><component :is="menu?X:Menu" :size="20"/></button>
      </div>
    </header>
    <main>
      <section id="product" class="wrap hero">
        <div>
          <div class="eyebrow" lang="en">Human-centered Intelligence</div>
          <h1 lang="en">Beyond answers.<br> Towards <br><em>understanding.</em></h1>
          <p>ODIRAG 是面向企业的智能知识检索系统。<br>让每一个回答有据可查，让每一次决策有迹可循。</p>
          <div class="actions">
            <RouterLink view-transition class="launch" to="/chat">开始问答 <ArrowRight :size="18"/></RouterLink>
            <a class="launch outline" href="#pipeline">探索工作原理 <ArrowDown :size="17"/></a>
          </div>
        </div>
        <FieldArt />
      </section>
      <section id="pipeline" class="wrap chapter">
        <div class="eyebrow">01 / How it works</div>
        <h2>从问题到答案</h2>
      </section>
    </main>
  </div>
</template>
