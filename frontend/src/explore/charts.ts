import type { EChartsCoreOption } from 'echarts/core'
import { delta, grouped, number, percent, ratio } from './model'
import type { Direction, MapView, Observation, Point, Topic } from './types'

export const hues = ['#2864b9', '#15827a', '#a86a12', '#7054a5', '#a74766', '#53688b']
const ink = '#19283d'
const quiet = '#526381'
const edge = '#e0e8f3'
const short = (text: string) => text.length > 32 ? text.slice(0, 31) + '…' : text
const clean = (text: string) => text.replace(/[{}|]/g, ' ')
const axisLabel = { color: quiet, fontSize: 11, hideOverlap: true }
const axisLine = { lineStyle: { color: edge } }

export type ChartSelection = { time?: string; topic?: number; paper?: Point }
export type Mark = ChartSelection & { value?: unknown; name?: string; seriesName?: string }
type Datum = { data: Mark; dataIndex: number; seriesName?: string }

function tip(trigger: 'item' | 'axis', formatter: (params: Datum[]) => string) {
  return {
    trigger, renderMode: 'richText', confine: true, borderColor: edge, textStyle: { color: ink, fontSize: 12 },
    formatter: (input: Datum | Datum[]) => formatter(Array.isArray(input) ? input : [input]),
  }
}

const name = (topic: Topic) => clean(topic.label)
const yearOrMonth = (row: Observation) => row.label.length > 4 ? row.label.slice(5) + '月' : row.label
const timelineAxis = (timeline: Observation[], gap = true) => ({
  type: 'category', boundaryGap: gap, data: timeline.map(yearOrMonth),
  axisLabel, axisTick: { show: false }, axisLine,
})
const valueAxis = (caption: string) => ({
  type: 'value', name: caption, nameTextStyle: axisLabel, axisLabel, splitNumber: 4,
  splitLine: { lineStyle: { color: edge } },
})

export function timelineChart(timeline: Observation[], topic: Topic | undefined, selected?: string): EChartsCoreOption {
  const shares = topic ? timeline.map(row => (ratio(row,topic.topic_no) ?? 0) * 100) : []
  const shareMax = Math.max(10,Math.ceil(Math.max(0,...shares) / 10) * 10)
  return {
    color: [hues[0], hues[1]],
    grid: { left: 48, right: topic ? 52 : 16, bottom: 60, top: 32 },
    xAxis: timelineAxis(timeline),
    yAxis: [{ ...valueAxis('论文量（篇）'), min: 0 }, ...(topic ? [{
      ...valueAxis('占比（%）'), min: 0, max: shareMax, splitNumber: 4, splitLine: { show: false },
      axisLabel: { ...axisLabel, formatter: '{value}%' },
    }] : [])],
    legend: { bottom: 0, textStyle: axisLabel },
    tooltip: tip('axis', marks => {
      const row = timeline[marks[0].dataIndex]
      if (!row || row.count == null) return (row?.label || '') + ' · 缺测'
      return [
        row.label + (row.partial ? '（未结束）' : ''),
        '归组论文 ' + number(row.count) + ' 篇',
        ...(topic ? [name(topic) + ' · ' + number(grouped(row,topic.topic_no)) + '/' + number(row.population) + ' 篇 · ' + percent(ratio(row,topic.topic_no))] : []),
      ].join('\n')
    }),
    series: [{
      name: '归组论文量', type: 'bar', barMaxWidth: 30,
      data: timeline.map(row => ({ time: row.label, value: row.count,
        itemStyle: { color: row.label === selected ? hues[0] : '#95b7e8', borderRadius: [3,3,0,0] } })),
    }, ...(topic ? [{
      name: '所选方向占比', type: 'line', yAxisIndex: 1, connectNulls: false,
      symbol: 'circle', symbolSize: 7, lineStyle: { width: 2 },
      data: timeline.map(row => {
        const share = ratio(row,topic.topic_no)
        return { time: row.label, topic: topic.topic_no, value: share === null ? null : share * 100 }
      }),
    }] : [])],
  }
}

// Reserve separate space for the period labels and the continuous color scale.
const heatGridPadding = { top: 8, bottom: 80 }

export function heatChartHeight(topicCount: number) {
  return Math.max(165, topicCount * 22) + heatGridPadding.top + heatGridPadding.bottom
}

export function heatChart(timeline: Observation[], topics: Topic[], compact: boolean): EChartsCoreOption {
  const observed: Mark[] = []
  const gaps: Mark[] = []
  let max = 1
  topics.forEach((topic, row) => timeline.forEach((period, column) => {
    const count = grouped(period,topic.topic_no)
    const mark = { time: period.label, topic: topic.topic_no, value: [column,row,count ?? 0] }
    if (count == null) gaps.push(mark)
    else {
      max = Math.max(max, count)
      observed.push(mark)
    }
  }))
  const rail = compact ? 96 : 172
  return {
    grid: { left: rail, right: 10, ...heatGridPadding },
    xAxis: timelineAxis(timeline),
    yAxis: { type: 'category', inverse: true, data: topics.map(topic => short(topic.label)), axisLine, axisTick: { show: false },
      axisLabel: { ...axisLabel, interval: 0, width: rail-12, overflow: 'truncate' } },
    visualMap: { min: 0, max, dimension: 2, seriesIndex: 0, orient: 'horizontal', left: 'center', bottom: 2,
      text: ['篇数高', '低'], textStyle: axisLabel, inRange: { color: ['#edf5ff','#8ab5ef','#2864b9'] } },
    tooltip: tip('item', ([mark]) => {
      const topic = topics.find(item => item.topic_no === mark.data.topic)
      const row = timeline.find(item => item.label === mark.data.time)
      if (!topic || !row) return ''
      const count = grouped(row,topic.topic_no)
      return name(topic) + '\n' + row.label + ' · ' + (count == null ? '缺测' : number(count) + ' 篇 · ' + percent(ratio(row,topic.topic_no)))
    }),
    series: [
      { type: 'heatmap', itemStyle: { borderColor: '#fff', borderWidth: 1 },
        data: observed.map(mark => {
          const value = mark.value as [number,number,number]
          return { ...mark, label: { color: value[2] > .68 * max ? '#fff' : ink } }
        }), label: { show: !compact, fontSize: 11, formatter: ({ value }: { value: number[] }) => value[2] } },
      { type: 'heatmap', data: gaps, itemStyle: { color: '#e1e5eb', borderColor: '#fff', borderWidth: 1 },
        label: { show: !compact, formatter: '—', color: quiet } },
    ],
  }
}

export function compareChart(items: Direction[], compact: boolean, prior: string, current: string): EChartsCoreOption {
  const rail = compact ? 96 : 172
  return {
    color: ['#95b0d5',hues[0]],
    grid: { left: rail, right: 24, bottom: 62, top: 8 },
    xAxis: { ...valueAxis(''), name: '论文占比（%）', nameLocation: 'middle', nameGap: 24, min: 0 },
    yAxis: { type: 'category', inverse: true, data: items.map(item => short(item.topic.label)), axisLine, axisTick: { show: false },
      axisLabel: { ...axisLabel, interval: 0, width: rail-12, overflow: 'truncate' } },
    legend: { bottom: 0, textStyle: axisLabel },
    tooltip: tip('axis', ([mark]) => {
      const item = items.find(row => row.topic.topic_no === mark.data.topic)
      if (!item) return ''
      return [name(item.topic), prior + ' · ' + number(item.previous_count) + ' 篇 · ' + percent(item.previous_share),
        current + ' · ' + number(item.count) + ' 篇 · ' + percent(item.share), delta(item.delta_pp)].join('\n')
    }),
    series: [
      { name:'对照期', type: 'bar', barMaxWidth: 10,
        data: items.map(item => ({ topic: item.topic.topic_no, value: item.previous_share == null ? null : item.previous_share * 100 })) },
      { name:'本期', type: 'bar', barMaxWidth: 10,
        data: items.map(item => ({ topic: item.topic.topic_no, value: item.share == null ? null : item.share * 100 })) },
    ],
  }
}

export function compositionChart(timeline: Observation[], topics: Topic[]): EChartsCoreOption {
  const leading = topics.slice(0,5)
  const groups = [...leading, undefined]
  return {
    color: hues,
    grid: { left: 45, right: 18, bottom: 62, top: 32 },
    xAxis: timelineAxis(timeline,false),
    yAxis: { ...valueAxis('论文量（篇）'), min: 0 },
    legend: { bottom: 0, type: 'scroll', textStyle: axisLabel },
    tooltip: tip('axis', marks => {
      const row = timeline[marks[0].dataIndex]
      return [row.label, ...marks.map(mark => clean(mark.seriesName || '') + ' · ' + number(mark.data.value as number | null) + ' 篇')].join('\n')
    }),
    series: groups.map((topic,index) => ({
      name: topic ? short(topic.label) : '其他方向', type: 'line', stack: 'members', showSymbol: false,
      connectNulls: false, lineStyle: { width: 2 }, areaStyle: { opacity: .27 },
      itemStyle: { color: hues[index] },
      data: timeline.map(row => {
        const value = topic ? grouped(row,topic.topic_no)
          : row.count == null ? null : Math.max(0,row.count - leading.reduce((sum, item) => sum + (grouped(row,item.topic_no) ?? 0),0))
        return { time: row.label, topic: topic?.topic_no, value }
      }),
    })),
  }
}

const mapAxes = { xy: ['x','y'], xz: ['x','z'], yz: ['y','z'] } as const
const component = { x: '1', y: '2', z: '3' } as const

export function mapChart(points: Point[], topics: Topic[], plane: Exclude<MapView, '3d'>, selected?: number): EChartsCoreOption {
  const [x, y] = mapAxes[plane]
  const size = points.length > 2000 ? 4 : 7
  const focus = topics.slice(0,5)
  const ids = new Set(focus.map(topic => topic.topic_no))
  return {
    color: hues,
    grid: { left: 37, right: 17, bottom: 60, top: 10 },
    xAxis: { ...valueAxis(''), scale: true, axisLabel: { show:false }, name:'投影分量 ' + component[x], nameLocation:'middle', nameGap:16 },
    yAxis: { ...valueAxis(''), scale: true, axisLabel: { show:false }, name:'投影分量 ' + component[y], nameLocation:'middle', nameGap:16 },
    legend: { bottom: 0, type: 'scroll', textStyle: axisLabel },
    dataZoom: [
      { type:'inside', xAxisIndex:0, filterMode:'none', zoomOnMouseWheel:'ctrl' },
      { type:'inside', yAxisIndex:0, filterMode:'none', zoomOnMouseWheel:'ctrl' },
    ],
    tooltip: tip('item', ([mark]) => {
      const paper = mark.data.paper
      return paper ? clean(paper.title).replace(/(.{45})/g,'$1\n') + '\n' + clean(topics.find(topic => topic.topic_no === paper.topic_no)?.label || '') : ''
    }),
    series: [...focus, undefined].map(topic => ({
      name: topic ? short(topic.label) : '其他方向', type:'scatter', symbol: topic ? 'circle' : 'diamond',
      data: points.filter(paper => topic ? paper.topic_no === topic.topic_no : !ids.has(paper.topic_no)).map(paper => ({
        paper, topic: paper.topic_no, value:[paper[x],paper[y]],
        symbolSize: paper.topic_no === selected ? size + 3 : size, itemStyle:{ opacity: paper.topic_no === selected ? .95 : .55 },
      })),
    })),
  }
}
