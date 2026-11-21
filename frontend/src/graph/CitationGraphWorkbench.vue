<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { ElButton, ElConfigProvider, ElDrawer } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import PaperReading from '../PaperReading.vue'
import type { ReadingContext, ReadingPaper } from '../reading-types'

const { context } = defineProps<{ context: {
  load: (openPaper: (item: ReadingPaper) => void) => Promise<HTMLElement | null>
  reading: ReadingContext
} }>()
const graph = ref<HTMLElement>()
const drawer = ref(false)
const paper = shallowRef<ReadingPaper>()
const error = ref('')
const loading = ref(false)
let disposed = false

function openPaper(item: ReadingPaper) {
  paper.value = item
  drawer.value = true
}

async function load() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    const panel = await context.load(openPaper)
    if (panel && !disposed) graph.value?.replaceChildren(panel)
  } catch (problem) {
    if (!disposed) error.value = problem instanceof Error ? problem.message : '暂时无法读取引用关系。'
  } finally {
    if (!disposed) loading.value = false
  }
}

onMounted(load)
onBeforeUnmount(() => { disposed = true })
</script>

<template>
  <ElConfigProvider :locale="zhCn">
    <section class="collection-workbench citation-workbench">
      <a class="collection-text-link collection-back" href="#search">← 返回论文检索</a>
      <header class="collection-workbench-heading"><h1>论文引用图</h1></header>
      <p v-if="loading" class="workbench-surface collection-status" role="status">正在读取引用关系…</p>
      <div v-if="error" class="workbench-surface collection-status citation-load-error">
        <p role="alert">{{ error }}</p><ElButton @click="load">重试</ElButton>
      </div>
      <div ref="graph" class="citation-workbench-content"></div>
    </section>
    <ElDrawer v-model="drawer" direction="rtl" title="论文详情" size="min(100%, 680px)" append-to-body destroy-on-close
      modal-class="workbench-drawer-overlay" class="workbench-drawer">
      <PaperReading v-if="paper" :key="paper.paper_id" :paper="paper" :reading="context.reading" />
    </ElDrawer>
  </ElConfigProvider>
</template>
