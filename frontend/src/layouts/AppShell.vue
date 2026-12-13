<script setup lang="ts">
import {
  Activity,
  BellRing,
  BookOpenText,
  Search,
  History,
  Settings,
  ChevronLeft,
  ClipboardCheck,
  DatabaseZap,
  FileSearch,
  FlaskConical,
  Gauge,
  LogOut,
  Menu,
  MessageSquareText,
  RadioTower,
  SearchCheck,
  ServerCog,
  X,
} from '@lucide/vue'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'

import { api } from '@/api/resources'
import type { HealthResponse } from '@/api/types'
import { auth } from '@/auth/state'
import Wordmark from '@/components/Wordmark.vue'
import StatusBadge from '@/components/StatusBadge.vue'

defineEmits<{ commands: [] }>()
const route = useRoute()
const router = useRouter()
const mobileOpen = ref(false)
const collapsed = ref(false)
const openButton = ref<HTMLButtonElement>()
const closeButton = ref<HTMLButtonElement>()
const mobile = matchMedia('(max-width:820px)')
function dismissNav() {
  mobileOpen.value = false
}
watch(
  mobileOpen,
  (open) => {
    if (mobile.matches) (open ? closeButton : openButton).value?.focus({ preventScroll: true })
  },
  { flush: 'post' },
)
watch(() => route.fullPath, dismissNav)
const health = ref<HealthResponse | null>(null)

const groups = [
  {
    label: '概览',
    items: [{ to: '/', label: '仪表盘', icon: Gauge }],
  },
  {
    label: '智能检索',
    items: [
      { to: '/chat', label: '问答与证据', icon: MessageSquareText },
      { to: '/history', label: '对话历史', icon: History },
    ],
  },
  {
    label: '知识库',
    items: [
      { to: '/sources', label: '来源', icon: RadioTower },
      { to: '/source-discovery', label: '来源发现', icon: SearchCheck },
      { to: '/crawl-tasks', label: '抓取任务', icon: DatabaseZap },
      { to: '/documents', label: '文档', icon: BookOpenText },
      { to: '/reviews', label: '人工审核', icon: ClipboardCheck },
    ],
  },
  {
    label: '质量工程',
    items: [
      { to: '/evaluations', label: '评估', icon: FileSearch },
      { to: '/experiments', label: '实验', icon: FlaskConical },
    ],
  },
  {
    label: '系统运维',
    items: [
      { to: '/monitoring', label: '监控与告警', icon: ServerCog },
      { to: '/settings', label: '设置与模型', icon: Settings },
      { to: '/activity', label: '反馈与日志', icon: Activity },
    ],
  },
]

const currentLabel = computed(() => String(route.meta.title ?? 'ODIRAG'))

let healthTimer: number | undefined

onMounted(() => {
  mobile.addEventListener('change', dismissNav)
  void api
    .health()
    .then((data) => (health.value = data))
    .catch(() => null)
  healthTimer = window.setInterval(async () => {
    health.value = await api.health().catch(() => null)
  }, 60_000)
})

onUnmounted(() => {
  mobile.removeEventListener('change', dismissNav)
  if (healthTimer !== undefined) window.clearInterval(healthTimer)
})

async function signOut(): Promise<void> {
  await auth.logout()
  await router.replace('/login')
}
</script>

<template>
  <div class="app-shell" :class="{ 'nav-collapsed': collapsed, 'mobile-nav-open': mobileOpen }">
    <aside class="sidebar" @keydown.esc="mobileOpen = false">
      <div class="brand-row">
        <Wordmark />
        <button
          class="icon-button sidebar-close"
          ref="closeButton"
          type="button"
          title="关闭导航"
          aria-label="关闭导航"
          @click="mobileOpen = false"
        >
          <X :size="19" aria-hidden="true" />
        </button>
      </div>

      <nav aria-label="主导航">
        <section v-for="group in groups" :key="group.label" class="nav-group">
          <h2>{{ group.label }}</h2>
          <RouterLink
            v-for="item in group.items"
            :key="item.to"
            :aria-label="item.label"
            :to="item.to"
            :title="collapsed ? item.label : undefined"
            @click="mobileOpen = false"
          >
            <component :is="item.icon" :size="18" aria-hidden="true" />
            <span>{{ item.label }}</span>
          </RouterLink>
        </section>
      </nav>

      <div class="sidebar-footer">
        <div class="sidebar-health">
          <BellRing :size="17" aria-hidden="true" />
          <StatusBadge :status="health?.status ?? 'unavailable'" />
        </div>
        <button class="nav-action" aria-label="退出登录" type="button" @click="signOut">
          <LogOut :size="18" aria-hidden="true" />
          <span>退出登录</span>
        </button>
      </div>
    </aside>

    <button class="nav-scrim" tabindex="-1" type="button" aria-label="关闭导航" @click="mobileOpen = false" />

    <div class="workspace" :inert="mobileOpen">
      <header class="topbar">
        <div class="topbar-leading">
          <button
            class="icon-button mobile-menu"
            ref="openButton"
            :aria-expanded="mobileOpen"
            type="button"
            title="打开导航"
            aria-label="打开导航"
            @click="mobileOpen = true"
          >
            <Menu :size="20" aria-hidden="true" />
          </button>
          <button
            class="icon-button collapse-button"
            type="button"
            :title="collapsed ? '展开导航' : '收起导航'"
            :aria-label="collapsed ? '展开导航' : '收起导航'"
            @click="collapsed = !collapsed"
          >
            <ChevronLeft :size="18" :class="{ rotate: collapsed }" aria-hidden="true" />
          </button>
          <span class="topbar-title">工作台 / {{ currentLabel }}</span>
        </div>
        <div class="user-chip">
          <button class="palette-trigger" aria-label="搜索命令" @click="$emit('commands')">
            <Search :size="15" /><span>快捷操作</span><kbd>⌘ K</kbd>
          </button>
          <span class="user-avatar">{{ auth.state.user?.username.slice(0, 1).toUpperCase() }}</span>
          <span>{{ auth.state.user?.username }}</span>
        </div>
      </header>

      <main class="page-content">
        <RouterView :key="route.path" />
      </main>
    </div>
  </div>
</template>
