<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { ElButton } from 'element-plus'
import type { Point, Topic } from './types'

const props = defineProps<{ points: Point[]; topics: Topic[] }>()
const emit = defineEmits<{ pick: [point: Point]; fallback: [] }>()
const element = ref<HTMLDivElement>()
const loading = ref(true)
const failed = ref(false)
const entry = '/static/explore-workbench/map-3d.js'
let disposed = false
let cleanup: (() => void) | undefined

onMounted(async () => {
  try {
    const { mountMap3d } = await import(/* @vite-ignore */ entry) as typeof import('./map-3d')
    if (!element.value || disposed) return
    const dispose = await mountMap3d(element.value,props.points,props.topics,point => emit('pick',point))
    if (disposed) dispose()
    else cleanup = dispose
  } catch {
    if (!disposed) failed.value = true
  } finally {
    if (!disposed) loading.value = false
  }
})

onBeforeUnmount(() => {
  disposed = true
  cleanup?.()
})
</script>

<template>
  <p v-if="loading" role="status" class="explore-caption">正在打开三维视图…</p>
  <div v-if="failed" role="status" class="explore-empty">
    <p>当前浏览器无法渲染三维视图。</p>
    <ElButton @click="emit('fallback')">切换到二维视图</ElButton>
  </div>
  <div ref="element" v-show="!failed" class="explore-map-3d" role="img" aria-label="可旋转的三维论文样本地图"></div>
</template>
