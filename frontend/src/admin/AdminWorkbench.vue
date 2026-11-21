<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElButton } from 'element-plus'
import { messageOf } from '../activity/activity-state'
import type { AdminContext, AdminSection } from './types'

const { context } = defineProps<{ context: AdminContext }>()
const body = ref<HTMLElement>()
const busy = ref(false)
const error = ref('')
let section: AdminSection | null = null
let disposed = false
const links = computed(() => context.groups.flatMap(group => group.links))
const title = computed(() => links.value.find(link => link.path === context.path)?.label || '管理工作台')

function navigate(event: Event) {
  const control = event.currentTarget as HTMLSelectElement
  location.hash = control.value
}

async function refresh() {
  if (busy.value || disposed) return
  error.value = ''
  busy.value = true
  try {
    if (section) await section.refresh()
    else {
      const loaded = await context.load()
      if (disposed) {
        loaded?.dispose()
        return
      }
      section = loaded
      if (section) body.value?.replaceChildren(section.node)
    }
  } catch (problem) {
    if (!disposed) error.value = messageOf(problem)
  } finally {
    if (!disposed) busy.value = false
  }
}

onMounted(() => {
  if (context.access === 'admin') void refresh()
})
onBeforeUnmount(() => {
  disposed = true
  section?.dispose()
})
</script>

<template>
  <section class="collection-workbench admin-workbench">
    <section v-if="context.access !== 'admin'" class="workbench-surface collection-empty">
      <h1>{{ context.access === 'guest' ? '登录后访问管理工作台' : '需要管理员权限' }}</h1>
      <a v-if="context.access === 'guest'" href="#account" class="collection-text-link">登录</a>
      <a v-else href="#search" class="collection-text-link">返回论文检索</a>
    </section>
    <div v-else class="admin-workbench-layout">
      <nav class="workbench-surface admin-workbench-nav" aria-label="管理导航">
        <div v-for="group in context.groups" :key="group.label" class="admin-nav-group">
          <p v-if="group.label">{{ group.label }}</p>
          <a v-for="link in group.links" :key="link.path" :href="'#' + link.path"
            :aria-current="context.path === link.path ? 'page' : undefined">{{ link.label }}</a>
        </div>
      </nav>
      <label class="workbench-surface admin-mobile-nav">
        管理页面
        <select aria-label="切换管理页面" :value="context.path" @change="navigate">
          <optgroup v-for="group in context.groups" :key="group.label" :label="group.label || '工作台'">
            <option v-for="link in group.links" :key="link.path" :value="link.path">{{ link.label }}</option>
          </optgroup>
        </select>
      </label>
      <div class="admin-workbench-main">
        <header class="collection-workbench-heading">
          <h1>{{ title }}</h1>
          <ElButton :loading="busy" @click="refresh">刷新状态</ElButton>
        </header>
        <div ref="body" class="admin-section-content"></div>
        <p v-if="error" class="workbench-surface collection-status admin-load-error" role="alert">{{ error }}</p>
      </div>
    </div>
  </section>
</template>
