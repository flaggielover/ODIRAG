<script setup lang="ts">
import { Search, CornerDownLeft } from '@lucide/vue'
import { computed, onMounted, onBeforeUnmount, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { auth } from '@/auth/state'

const router = useRouter()
const dialog = ref<HTMLDialogElement>()
const query = ref('')
const active = ref(0)
const commands = computed(() => {
  const routes = router
    .getRoutes()
    .filter((r) => r.meta.title && !r.path.includes(':') && r.path !== '/login' && r.path !== '/overview')
    .map((r) => ({ name: String(r.meta.title), path: r.path }))
  const items = [
    { name: '产品首页', path: '/overview' },
    { name: '交互体验', path: '/overview#explore' },
    { name: '系统架构', path: '/overview#architecture' },
    { name: '工作原理', path: '/overview#pipeline' },
    { name: '开始问答', path: '/chat', focus: '#composer' },
    { name: '搜索知识库文档', path: '/documents', focus: '#document-query' },
    ...(auth.authenticated.value ? routes : [{ name: '登录工作台', path: '/login' }]),
  ]
  return items.filter((item) => (item.name + ' ' + item.path).includes(query.value.trim().toLowerCase()))
})
watch(query, () => {
  active.value = 0
})
function show() {
  if (document.querySelector('.modal-dialog')) return
  query.value = ''
  active.value = 0
  dialog.value?.showModal()
}
function key(event: KeyboardEvent) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    if (dialog.value?.open) dialog.value.close()
    else show()
  }
}
async function choose(i: number) {
  const item = commands.value[i]
  if (!item) return
  dialog.value?.close()
  await router.push(item.path)
  await nextTick()
  if ('focus' in item && typeof item.focus === 'string')
    document.querySelector<HTMLElement>(item.focus)?.focus()
}
function move(by: number) {
  const count = commands.value.length
  if (!count) return
  active.value = (active.value + by + count) % count
  dialog.value
    ?.querySelector('#command-' + active.value)
    ?.scrollIntoView({ block: 'nearest', behavior: 'instant' })
}
onMounted(() => window.addEventListener('keydown', key))
onBeforeUnmount(() => window.removeEventListener('keydown', key))
defineExpose({ show })
</script>
<template>
  <dialog ref="dialog" aria-label="命令面板" @click.self="dialog?.close()">
    <div>
      <label
        ><Search :size="18" /><input
          v-model="query"
          autofocus
          role="combobox"
          aria-label="搜索页面或操作"
          placeholder="搜索页面或操作"
          aria-expanded="true"
          aria-controls="commands"
          :aria-activedescendant="commands.length ? 'command-' + active : undefined"
          @keydown.down.prevent="move(1)"
          @keydown.up.prevent="move(-1)"
          @keydown.enter.prevent="!$event.isComposing && choose(active)"
        /><kbd>Esc</kbd></label
      >
      <div id="commands" role="listbox" aria-label="可用命令">
        <div
          v-for="(item, i) in commands"
          :id="'command-' + i"
          :key="item.name"
          role="option"
          :aria-selected="i === active"
          @click="choose(i)"
          @mousemove="active = i"
        >
          {{ item.name }} <CornerDownLeft v-if="active === i" :size="16" />
        </div>
      </div>
      <p v-if="!commands.length" role="status">没有匹配的命令</p>
    </div>
  </dialog>
</template>
<style scoped>
dialog {
  margin: 14vh auto 0;
  width: min(520px, 94vw);
  padding: 0;
  background: var(--surface);
  border: var(--rule);
  color: var(--text);
  box-shadow: var(--shadow);
  border-radius: 16px;
}
dialog[open] {
  animation: arrive 0.25s var(--ease);
}
dialog::backdrop {
  background: #29272255;
}
label,
[role='option'] {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 12px 16px;
}
label {
  border-bottom: var(--rule);
  padding-block: 18px;
}
input {
  background: transparent;
  border: none;
  min-width: 0;
  flex: 1;
}
dialog input:focus-visible {
  outline: none;
  box-shadow: none;
}
label:focus-within {
  border-color: var(--focus);
}
[role='listbox'] {
  max-height: 52vh;
  overflow: auto;
  padding: 8px;
}
[role='option'] {
  cursor: pointer;
  font-size: 15px;
  border-radius: 8px;
}
[aria-selected='true'] {
  color: var(--primary);
  background: var(--primary-soft);
}
p {
  text-align: center;
  color: var(--text-muted);
}
</style>
