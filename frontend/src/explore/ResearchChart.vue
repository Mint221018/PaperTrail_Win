<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { init, use, type EChartsCoreOption, type EChartsType } from 'echarts/core'
import { BarChart, HeatmapChart, LineChart, ScatterChart } from 'echarts/charts'
import { DataZoomInsideComponent, GridComponent, LegendComponent, TooltipComponent, VisualMapContinuousComponent } from 'echarts/components'
import { CanvasRenderer, SVGRenderer } from 'echarts/renderers'
import type { ChartSelection, Mark } from './charts'

use([BarChart, HeatmapChart, LineChart, ScatterChart, GridComponent, LegendComponent,
  TooltipComponent, VisualMapContinuousComponent, DataZoomInsideComponent, CanvasRenderer, SVGRenderer])

const props = withDefaults(defineProps<{ option: EChartsCoreOption; label: string; height?: number; renderer?: 'svg' | 'canvas'; preserveZoom?: boolean }>(), { height: 290, renderer: 'svg' })
const emit = defineEmits<{ pick: [value: ChartSelection] }>()
const root = ref<HTMLElement>()
let instance: EChartsType | undefined
let observer: ResizeObserver | undefined

function paint() {
  instance?.dispatchAction({ type: 'hideTip' })
  instance?.setOption({ animation: false, textStyle: { fontFamily: 'inherit' }, ...props.option }, { notMerge: !props.preserveZoom })
}

watch(() => props.option, paint)
onMounted(() => {
  if (!root.value) return
  instance = init(root.value, undefined, { renderer: props.renderer })
  instance.on('click', event => {
    const item = event.data as Mark | undefined
    if (item && (item.time || item.topic != null || item.paper)) emit('pick', item)
  })
  observer = new ResizeObserver(() => instance?.resize())
  observer.observe(root.value)
  paint()
})
onBeforeUnmount(() => {
  observer?.disconnect()
  instance?.dispose()
})
</script>

<template>
  <div ref="root" class="explore-plot" role="img" :aria-label="label" :style="{ height: height + 'px' }"></div>
</template>
