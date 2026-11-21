<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElButton, ElConfigProvider, ElDrawer, ElOption, ElSelect, ElTabPane, ElTabs } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import type { Paper } from '../search-types'
import PaperReading from '../PaperReading.vue'
import ResearchChart from './ResearchChart.vue'
import Map3D from './Map3D.vue'
import { compareChart, compositionChart, heatChart, heatChartHeight, mapChart, timelineChart, type ChartSelection } from './charts'
import { canReadYear, chooseRelease, comparisonOptions, delta, entries, grouped, hash, interval, key, monthBack,
  number, percent, ratio, readingScope, resultWindow } from './model'
import type { Catalog, ExploreContext, Landscape, MapScope, MapView, Period, Scope, Sort, Statistics, Topic, View } from './types'

const { context } = defineProps<{ context: ExploreContext }>()
const saved = Object.fromEntries(context.preferences)
const catalog = ref<Catalog>()
const period = ref<Period>('month')
const version = ref('')
const from = ref('')
const to = ref('')
const through = ref('')
const width = ref('1')
const compare = ref('')
const order = ref<Sort>(saved.sort === 'growth' ? 'growth' : 'activity')
const view = ref<View>(saved.view === 'composition' || saved.view === 'map' ? saved.view : 'compare')
const stats = ref<Statistics>()
const busy = ref(true)
const error = ref('')
const keyword = ref('')
const searchInput = ref<HTMLInputElement>()
const selected = ref<number>()
const point = ref('')
const heatPage = ref(0)
const sample = ref<Landscape>()
const sampleError = ref('')
const sampleBusy = ref(false)
const mapLimits = ['1000','2000','5000']
const mapModes = [
  { value:'xy', label:'二维 · 分量 1／2' },
  { value:'xz', label:'二维 · 分量 1／3' },
  { value:'yz', label:'二维 · 分量 2／3' },
  { value:'3d', label:'三维 · 分量 1／2／3' },
] as const
const mapLimit = ref(mapLimits.includes(saved.map_limit) ? saved.map_limit : '2000')
const mapScope = ref<MapScope>(saved.map_scope === 'release' ? 'release' : 'window')
const projection = ref<MapView>(mapModes.find(item => item.value === saved.projection)?.value || 'xy')
const representatives = ref<Paper[]>([])
const paper = ref<Paper>()
const selectionPanel = ref<HTMLElement>()
const drawerOpen = ref(false)
const media = matchMedia('(max-width: 700px)')
const narrow = ref(media.matches)
const chartRows = 12
let revision = 0
let mapRevision = 0
let requestedMap = ''
let papersRevision = 0

const monthly = computed(() => !!catalog.value && !!entries(catalog.value,'month').length)
const annual = computed(() => !!catalog.value && !!entries(catalog.value,'year').length)
const releases = computed(() => catalog.value ? entries(catalog.value,period.value) : [])
const release = computed(() => releases.value.find(entry => key(entry,period.value) === version.value))
const months = computed(() => release.value?.job.monthly?.months || [])
const years = computed(() => {
  const params = release.value?.job.params
  return params ? Array.from({length:params.year_to-params.year_from+1},(_,index) => String(params.year_from+index)) : []
})
const comparisons = computed(() => comparisonOptions(period.value === 'month' ? months.value
  : release.value?.job.report?.annual?.years.filter(row => row.input_count !== 0).map(row => String(row.year)) || [],
  period.value,from.value,through.value,width.value))
const widths = computed(() => ['1','2','3'].filter(option => !months.value.length || !through.value
  || monthBack(through.value,Number(option)) >= months.value[0]))

const timeline = computed(() => stats.value?.timeline || [])
const topics = computed(() => {
  const current = (stats.value?.items || []).slice().sort((left,right) => right.count-left.count)
  return [...new Map([
    ...current.map(item => [item.topic.topic_no,item.topic] as const),
    ...(release.value?.topics || []).map(topic => [topic.topic_no,topic] as const),
  ]).values()]
})
const topic = computed(() => topics.value.find(item => item.topic_no === selected.value))
const row = computed(() => stats.value?.items.find(item => item.topic.topic_no === selected.value))
const observation = computed(() => timeline.value.find(item => item.label === point.value))
const heatTopics = computed(() => topics.value.slice(heatPage.value * chartRows,(heatPage.value + 1) * chartRows))
const heatPages = computed(() => Math.ceil(topics.value.length / chartRows))
const trending = computed(() => (stats.value?.items || []).filter(item => order.value === 'growth' ? item.is_rising : item.count > 0)
  .sort((a,b) => order.value === 'growth' ? (b.delta_pp ?? 0)-(a.delta_pp ?? 0) : b.count-a.count))
const prior = computed(() => interval(stats.value?.previous_from,stats.value?.previous_to))
const current = computed(() => stats.value ? resultWindow(period.value,stats.value) : '')
const limited = computed(() => stats.value?.comparison_reasons || [])
const ready = computed(() => stats.value?.status === 'ready')
const coverage = computed(() => {
  const result = stats.value
  if (!result) return null
  if (period.value === 'month') return result.date_coverage
  return result.input_count ? (result.abstract_count ?? 0) / result.input_count : null
})
const selectedRange = computed(() => observation.value?.label || current.value)
const exact = computed(() => period.value === 'month' || !!(release.value && stats.value && canReadYear(release.value,
  observation.value ? Number(observation.value.label) : stats.value.year_from,
  observation.value ? Number(observation.value.label) : stats.value.year_to)))
const selectedCount = computed(() => topic.value && observation.value ? grouped(observation.value,topic.value.topic_no)
  : stats.value?.current_observed === false ? null : row.value?.count)
const selectedShare = computed(() => topic.value && observation.value ? ratio(observation.value,topic.value.topic_no) : row.value?.share)
const comparisonRows = computed(() => (stats.value?.items || []).filter(item => item.previous_share != null && item.share != null)
  .sort((a,b) => order.value === 'growth' ? (b.delta_pp ?? 0)-(a.delta_pp ?? 0) : b.count-a.count))
const trendPlot = computed(() => timelineChart(timeline.value,topic.value,point.value))
const heatPlot = computed(() => heatChart(timeline.value,heatTopics.value,narrow.value))
const comparisonPlot = computed(() => compareChart(comparisonRows.value,narrow.value,prior.value,current.value))
const compositionPlot = computed(() => compositionChart(timeline.value,topics.value))
const mapPlot = computed(() => mapChart(sample.value?.items || [],topics.value,
  projection.value === '3d' ? 'xy' : projection.value,selected.value))
const mapVariance = computed(() => (sample.value?.explained_variance || []).map((value,index) =>
  '分量 ' + (index + 1) + ' ' + percent(value)).join(' · '))
const mapPapers = computed(() => sample.value?.items.filter(item => item.topic_no === selected.value) || [])

function updateNarrow(event: MediaQueryListEvent) { narrow.value = event.matches }

function queryForCatalog() {
  const query: Scope = {}
  if (saved.series && saved.release) for (const field of ['series','release','stats_run']) {
    if (saved[field]) query[field] = saved[field]
  }
  return query
}

function setVersion(restore = false) {
  if (!catalog.value) return
  const entry = chooseRelease(releases.value,period.value,restore ? saved : {},catalog.value.default_hotspot)
  version.value = entry ? key(entry,period.value) : ''
  setWindow(restore)
}

function setWindow(restore = false) {
  const entry = release.value
  if (!entry) return
  const monthly = entry.job.monthly
  if (period.value === 'month' && monthly) {
    through.value = restore && months.value.includes(saved.month_to) ? saved.month_to
      : monthly.default_window?.month_to || months.value.at(-1) || ''
    width.value = restore && widths.value.includes(saved.months) ? saved.months : String(monthly.default_window?.months || 1)
  } else {
    const relevantYears = entry.job.report?.annual?.years || []
    const last = String(Math.max(...relevantYears.map(item => item.year)))
    const sameSeries = restore && entry.series.id === saved.series
    from.value = sameSeries && years.value.includes(saved.from) ? saved.from : last
    to.value = sameSeries && years.value.includes(saved.to) && saved.to >= from.value ? saved.to : from.value
  }
  compare.value = restore && comparisons.value.includes(saved.compare_to) ? saved.compare_to : ''
}

function currentParameters(): Scope {
  const entry = release.value
  if (!entry) return {}
  const identity = { series:entry.series.id, release:entry.job.id, period:period.value }
  const comparison = compare.value ? { compare_to:compare.value } : {}
  return period.value === 'month'
    ? { ...identity, stats_run:entry.job.monthly?.run_id ?? '', month_to:through.value, months:width.value, compare_to:comparison.compare_to ?? '' }
    : { ...identity, year_from:from.value, year_to:to.value, compare_to:comparison.compare_to ?? '' }
}

function origin(): Scope {
  const query = currentParameters()
  const result: Scope = { ...query, sort:order.value, view:view.value }
  if (query.year_from) {
    result.from = query.year_from
    result.to = query.year_to
    delete result.year_from
    delete result.year_to
  }
  if (selected.value !== undefined) result.direction = String(selected.value)
  if (point.value) result.point = point.value
  if (view.value === 'map') Object.assign(result,{
    map_scope:mapScope.value, map_limit:mapLimit.value, projection:projection.value,
  })
  return result
}

function saveLocation() {
  if (ready.value && release.value) history.replaceState(history.state,'',hash('explore',origin()))
}

function resetAfterQuery(restore: boolean) {
  point.value = restore && timeline.value.some(item => item.label === saved.point) ? saved.point : ''
  const id = restore && saved.direction !== undefined ? Number(saved.direction) : selected.value
  selected.value = topics.value.find(item => item.topic_no === id)?.topic_no ?? topics.value[0]?.topic_no
  heatPage.value = Math.max(0,Math.floor(topics.value.findIndex(item => item.topic_no === selected.value) / chartRows))
}

async function load(restore = false) {
  if (!release.value) return
  if (period.value === 'year' && from.value > to.value) to.value = from.value
  if (period.value === 'month' && !widths.value.includes(width.value)) width.value = widths.value.at(-1) || '1'
  if (!comparisons.value.includes(compare.value)) compare.value = ''
  const token = ++revision
  mapRevision++
  requestedMap = ''
  sample.value = undefined
  sampleBusy.value = false
  sampleError.value = ''
  papersRevision++
  busy.value = true
  error.value = ''
  try {
    const result = await context.statistics({ ...currentParameters(), sort:'activity' })
    if (token !== revision) return
    stats.value = result
    resetAfterQuery(restore)
    saveLocation()
    void loadRepresentatives()
    if (view.value === 'map') void loadMap()
  } catch (problem) {
    if (token !== revision) return
    stats.value = undefined
    error.value = problem instanceof Error ? problem.message : '读取统计失败，请重试。'
  } finally {
    if (token === revision) busy.value = false
  }
}

async function start() {
  const token = ++revision
  busy.value = true
  error.value = ''
  try {
    catalog.value = await context.catalog(queryForCatalog())
    if (token !== revision) return
    const wanted = saved.period ?? (saved.series && !entries(catalog.value,'month').some(item => item.series.id === saved.series) ? 'year' : catalog.value.default_hotspot?.period)
    period.value = monthly.value && (!annual.value || wanted !== 'year') ? 'month' : 'year'
    setVersion(true)
    if (release.value) return await load(true)
  } catch (problem) {
    if (token === revision) error.value = problem instanceof Error ? problem.message : '读取主题发布信息失败。'
  } finally {
    if (token === revision) busy.value = false
  }
}

function selectPeriod(value: Period) {
  period.value = value
  setVersion()
  void load()
}
function selectRelease(value: string) {
  version.value = value
  setWindow()
  void load()
}

function scope() {
  if (!release.value || !stats.value) return {}
  return readingScope(release.value,period.value,stats.value,observation.value)
}

function readingUrl() {
  if (!topic.value) return undefined
  const previous = Object.fromEntries(Object.entries(origin()).map(([field,value]) => ['hot_' + field,value]))
  return hash('system-collection',{ ...scope(), topic:String(topic.value.topic_no), ...previous })
}

async function loadRepresentatives() {
  const token = ++papersRevision
  const selection = topic.value
  if (!selection) return
  if (!observation.value) {
    representatives.value = row.value?.representative_papers || []
    return
  }
  representatives.value = []
  if (!exact.value || observation.value.count == null || selectedCount.value === 0) return
  try {
    const result = await context.samples({ ...scope(), topic:String(selection.topic_no), limit:'3' })
    if (token === papersRevision) representatives.value = result.items
  } catch {
    // The matching collection remains directly accessible from the link.
  }
}

function pick(value: ChartSelection) {
  if (value.paper) {
    selected.value = value.paper.topic_no
    openPaper(value.paper)
    saveLocation()
    return
  }
  if (value.topic !== undefined) {
    selected.value = value.topic
    heatPage.value = Math.max(0,Math.floor(topics.value.findIndex(item => item.topic_no === value.topic) / chartRows))
  }
  point.value = value.time || ''
  saveLocation()
  void loadRepresentatives()
  if (view.value === 'map') void loadMap()
}

function pickFromChart(value: ChartSelection) {
  pick(value)
  if (narrow.value && !value.paper) selectionPanel.value?.scrollIntoView({ block:'nearest' })
}

function openPaper(value: Paper) {
  paper.value = value
  drawerOpen.value = true
}

function mapParameters(): Scope | undefined {
  const entry = release.value
  if (!entry || !ready.value) return
  if (mapScope.value === 'release') return { series:entry.series.id, release:entry.job.id, limit:mapLimit.value }
  if (!exact.value || observation.value && observation.value.count == null) return
  return { ...scope(), limit:mapLimit.value }
}

async function loadMap() {
  const query = mapParameters()
  const signature = query ? new URLSearchParams(query).toString() : ''
  if (signature && signature === requestedMap && (sampleBusy.value || sample.value)) return
  requestedMap = signature
  const token = ++mapRevision
  sample.value = undefined
  sampleError.value = ''
  if (!query) {
    sampleBusy.value = false
    sampleError.value = observation.value?.count === null ? '所选时期缺测，可切换到完整发布版。'
      : '这个窗口没有可用的冻结成员，可切换到完整发布版。'
    return
  }
  sampleBusy.value = true
  try {
    const result = await context.landscape(query)
    if (token !== mapRevision) return
    sample.value = result
    if (result.dimensions < 3) projection.value = 'xy'
    saveLocation()
  } catch (problem) {
    if (token === mapRevision) sampleError.value = problem instanceof Error ? problem.message : '论文地图读取失败。'
  } finally {
    if (token === mapRevision) sampleBusy.value = false
  }
}

function updateMap() {
  saveLocation()
  void loadMap()
}

function chooseView(value: View) {
  view.value = value
  saveLocation()
  if (value === 'map' && !sample.value && !sampleBusy.value) void loadMap()
}

watch([order, projection], saveLocation)
onMounted(() => {
  if (searchInput.value) searchInput.value.after(context.suggest(searchInput.value))
  media.addEventListener('change',updateNarrow)
  void start()
})
onBeforeUnmount(() => {
  revision++; mapRevision++; papersRevision++
  media.removeEventListener('change',updateNarrow)
})
</script>

<template>
  <ElConfigProvider :locale="zhCn" :empty-values="[undefined, null]">
    <section class="explore-workbench" aria-label="选题探索">
      <header class="explore-heading">
        <h1>选题探索</h1>
        <form class="explore-search" @submit.prevent="context.search(keyword.trim())">
          <input ref="searchInput" v-model="keyword" type="search" aria-label="检索关键词" maxlength="200" placeholder="输入关键词或 DOI">
          <ElButton type="primary" :icon="Search" native-type="submit">检索论文</ElButton>
        </form>
      </header>

      <section v-if="catalog && release" class="explore-surface explore-filters" aria-label="统计范围">
        <div class="explore-field"><span>分析系列</span>
          <ElSelect :model-value="version" aria-label="分析系列" @change="selectRelease">
            <ElOption v-for="entry in releases" :key="key(entry,period)" :value="key(entry,period)"
              :label="entry.series.name + (catalog.items.some(item => key(item,period) === key(entry,period)) ? '' : '（历史版）')" />
          </ElSelect>
        </div>
        <div class="explore-field"><span>统计粒度</span>
          <ElSelect :model-value="period" aria-label="统计粒度" @change="selectPeriod">
            <ElOption v-if="monthly" value="month" label="月度" /><ElOption v-if="annual" value="year" label="年度" />
          </ElSelect>
        </div>
        <template v-if="period === 'month'">
          <div class="explore-field"><span>结束月份</span>
            <ElSelect v-model="through" aria-label="结束月份" @change="load()"><ElOption v-for="month in months" :key="month" :value="month" :label="month" /></ElSelect>
          </div>
          <div class="explore-field"><span>统计窗口</span>
            <ElSelect v-model="width" aria-label="统计窗口" @change="load()"><ElOption v-for="item in widths" :key="item" :value="item" :label="'最近' + item + '个月'" /></ElSelect>
          </div>
        </template>
        <template v-else>
          <div class="explore-field"><span>开始年份</span>
            <ElSelect v-model="from" aria-label="开始年份" @change="load()"><ElOption v-for="year in years" :key="year" :value="year" :label="year" /></ElSelect>
          </div>
          <div class="explore-field"><span>结束年份</span>
            <ElSelect v-model="to" aria-label="结束年份" @change="load()"><ElOption v-for="year in years.filter(year => year >= from)" :key="year" :value="year" :label="year" /></ElSelect>
          </div>
        </template>
        <div class="explore-field"><span>对照期</span>
          <ElSelect v-model="compare" aria-label="对照期" @change="load()">
            <ElOption value="" label="自动对照" /><ElOption v-for="item in comparisons" :key="item" :value="item" :label="item" />
          </ElSelect>
        </div>
        <ElButton :loading="busy" @click="load()">更新视图</ElButton>
      </section>

      <section v-if="busy" class="explore-surface explore-status" role="status">正在读取已发布统计…</section>
      <section v-else-if="error" class="explore-surface explore-status" role="alert"><p>{{ error }}</p><ElButton @click="release ? load() : start()">重试</ElButton></section>
      <section v-else-if="!ready || !stats" class="explore-surface explore-status">
        {{ stats?.reason || '暂无已发布统计。可以检索论文，或查看已发布的系统论文集。' }}
      </section>

      <template v-else>
        <section class="explore-surface explore-summary" aria-label="统计概览">
          <div><span>{{ current }} · 归组论文</span><strong>{{ stats.current_observed === false ? '暂无' : number(stats.usable_count) }}<small v-if="stats.current_observed !== false"> 篇</small></strong></div>
          <div><span>活跃方向</span><strong>{{ stats.items.filter(item => item.is_active).length }}<small> 个</small></strong></div>
          <div><span>{{ period === 'month' ? '可靠月份覆盖' : '有效摘要覆盖' }}</span><strong>{{ percent(coverage) }}</strong></div>
          <div><span>占比升温方向</span><strong>{{ stats.comparison_allowed ? stats.items.filter(item => item.is_rising).length : '暂不可比' }}<small v-if="stats.comparison_allowed"> 个</small></strong></div>
        </section>
        <p class="explore-scope">本期 {{ current }}
          <template v-if="stats.comparison_allowed"> · 对照 {{ prior }}</template>
          · {{ stats.selection_complete ? '所选库内范围' : '样本分析' }}
          <template v-if="stats.comparison_mode === 'historical'"> · 跨期对照，间隔 {{ stats.comparison_gap_months ?? stats.comparison_gap_years ?? 0 }} {{ period === 'month' ? '个月' : '年' }}</template>
          <template v-if="stats.comparison_limited"> · 库内参考变化</template>
        </p>

        <div class="explore-grid">
          <div class="explore-panels">
            <section class="explore-surface explore-panel">
              <header class="explore-panel-header"><div><h2>论文量与方向占比</h2><p>柱形读左轴，折线读右轴。<template v-if="timeline.length">展示 {{ interval(timeline[0].label,timeline[timeline.length - 1].label) }}。</template></p></div></header>
              <ResearchChart v-if="timeline.length" :option="trendPlot" :label="(period === 'month' ? '月度' : '年度') + '论文量与方向占比组合图'" @pick="pickFromChart" />
              <p v-else class="explore-empty">当前发布版暂无逐期明细。</p>
              <div class="explore-inline-controls" v-if="timeline.length">
                <span>查看时段</span>
                <ElSelect :model-value="point" aria-label="查看时段" @change="time => pick({ time })">
                  <ElOption value="" label="当前统计窗口" />
                  <ElOption v-for="item in timeline" :key="item.label" :value="item.label" :label="item.label + (item.count == null ? '（缺测）' : item.partial ? '（未结束）' : '')" />
                </ElSelect>
              </div>
            </section>

            <section v-if="timeline.length && heatTopics.length" class="explore-surface explore-panel">
              <header class="explore-panel-header">
                <div><h2>研究热力图</h2><p>颜色表示论文篇数。灰色为缺测，点击单元格查看该方向和时段。</p></div>
                <div v-if="heatPages > 1" class="explore-pages">
                  <ElButton size="small" :disabled="heatPage === 0" @click="heatPage--">上一组</ElButton>
                  <span>{{ heatPage + 1 }}/{{ heatPages }}</span>
                  <ElButton size="small" :disabled="heatPage + 1 === heatPages" @click="heatPage++">下一组</ElButton>
                </div>
              </header>
              <ResearchChart :option="heatPlot" label="研究方向与时间热力图" :height="heatChartHeight(heatTopics.length)" @pick="pickFromChart" />
            </section>

            <section class="explore-surface explore-panel">
              <header class="explore-panel-header"><h2>专题分析</h2></header>
              <ElTabs :model-value="view" @tab-change="value => chooseView(value as View)">
                <ElTabPane name="compare" label="前后占比">
                  <p v-if="!stats.comparison_allowed || !comparisonRows.length" class="explore-empty">当前窗口没有可用对照数据。</p>
                  <template v-else>
                    <p class="explore-caption">{{ prior }} 对照 {{ current }}，各期使用自己的统计分母。</p>
                    <ResearchChart v-if="view === 'compare'" :option="comparisonPlot" label="前后两期方向占比配对图" :height="Math.max(235,comparisonRows.length * 24 + 70)" @pick="pickFromChart" />
                  </template>
                </ElTabPane>
                <ElTabPane name="composition" label="研究构成">
                  <p class="explore-caption">本期篇数前五的方向单列，其余归入「其他方向」。</p>
                  <ResearchChart v-if="view === 'composition' && timeline.length" :option="compositionPlot" label="各期研究方向篇数堆叠图" @pick="pickFromChart" />
                  <p v-else-if="!timeline.length" class="explore-empty">当前发布版暂无逐期明细。</p>
                </ElTabPane>
                <ElTabPane name="map" label="论文地图">
                  <div class="explore-map-controls">
                    <div class="explore-field"><span>地图范围</span>
                      <ElSelect v-model="mapScope" aria-label="地图范围" @change="updateMap">
                        <ElOption value="window" label="当前统计窗口" /><ElOption value="release" label="完整发布版" />
                      </ElSelect>
                    </div>
                    <div class="explore-field"><span>显示上限</span>
                      <ElSelect v-model="mapLimit" aria-label="地图显示上限" @change="updateMap">
                        <ElOption v-for="limit in mapLimits" :key="limit" :value="limit" :label="number(Number(limit)) + ' 篇'" />
                      </ElSelect>
                    </div>
                    <div class="explore-field"><span>投影视图</span>
                      <ElSelect v-model="projection" aria-label="投影视图" :disabled="sampleBusy || !sample?.items.length">
                        <ElOption v-for="mode in mapModes" :key="mode.value" :value="mode.value" :label="mode.label"
                          :disabled="mode.value !== 'xy' && (sample?.dimensions ?? 0) < 3" />
                      </ElSelect>
                    </div>
                  </div>
                  <div v-if="sampleBusy" class="explore-empty" role="status">正在计算地图坐标…</div>
                  <div v-else-if="sampleError" class="explore-empty" role="alert">
                    <p>{{ sampleError }}</p><ElButton v-if="mapParameters()" @click="loadMap">重试</ElButton>
                  </div>
                  <template v-else-if="sample">
                    <p class="explore-caption">
                      {{ interval(sample.window[0],sample.window[1]) }}
                      · {{ number(sample.items.length) }} / {{ number(sample.population_size) }} 篇
                      · {{ sample.sample_size < sample.population_size ? '按方向分层抽样' : '该范围全部成员' }}
                    </p>
                    <p v-if="sample.items.length" class="explore-caption">
                      题名与摘要的 TF-IDF 投影 · 样本特征的方差占比 {{ mapVariance }}。
                      {{ projection === '3d' ? '拖动旋转，滚轮缩放，点选打开详情。' : 'Ctrl+滚轮缩放，点选打开详情。' }}
                    </p>
                    <template v-if="view === 'map' && sample.items.length">
                      <Map3D v-if="projection === '3d'" :points="sample.items" :topics="topics"
                        @pick="paper => pickFromChart({ paper })" @fallback="projection = 'xy'" />
                      <ResearchChart v-else :key="projection" :option="mapPlot" renderer="canvas" preserve-zoom label="论文样本二维文本投影" @pick="pickFromChart" />
                    </template>
                    <p v-else-if="!sample.items.length" class="explore-empty">{{ sample.reason || '该窗口暂无可用样本。' }}</p>
                    <div v-if="mapPapers.length" class="explore-inline-controls">
                      <span>打开所选方向的样本</span>
                      <ElSelect model-value="" filterable placeholder="输入题名筛选样本" aria-label="打开所选方向的样本"
                        @change="id => { const entry = mapPapers.find(item => item.paper_id === id); if (entry) openPaper(entry) }">
                        <ElOption v-for="item in mapPapers" :key="item.paper_id" :value="item.paper_id" :label="item.title" />
                      </ElSelect>
                    </div>
                  </template>
                </ElTabPane>
              </ElTabs>
            </section>
          </div>

          <aside class="explore-aside">
            <section v-if="topic" ref="selectionPanel" class="explore-surface explore-panel explore-selection" aria-label="方向详情">
              <div class="explore-field"><h2>方向详情</h2>
                <ElSelect :model-value="selected" aria-label="选择研究方向" @change="topic => pick({ topic, time:point })">
                  <ElOption v-for="item in topics" :key="item.topic_no" :value="item.topic_no" :label="item.label" />
                </ElSelect>
              </div>
              <div class="explore-readout" aria-live="polite">
                <p>{{ selectedRange }}<span v-if="observation?.partial">（未结束）</span></p>
                <strong>{{ number(selectedCount) }}<small v-if="selectedCount != null"> 篇</small></strong>
                <span>占比 {{ percent(selectedShare) }}</span>
                <p v-if="!observation && stats.comparison_allowed">{{ delta(row?.delta_pp) }}<span v-if="row?.growth_status === 'small_sample'"> · 小样本</span></p>
              </div>
              <p v-if="topic.summary" class="explore-topic-summary">{{ topic.summary }}</p>
              <ul v-if="representatives.length" class="explore-papers">
                <li v-for="item in representatives" :key="item.paper_id">
                  <button type="button" class="explore-paper-button" @click="openPaper(item)">{{ item.title }}</button>
                </li>
              </ul>
              <a v-if="readingUrl() && (selectedCount || !exact)" class="el-button el-button--primary" :href="readingUrl()">{{ exact ? '查看该时段论文' : '查看完整主题' }}</a>
            </section>

            <section class="explore-surface explore-panel">
              <header class="explore-panel-header"><h2>方向列表</h2></header>
              <ElSelect v-model="order" aria-label="发现方式">
                <ElOption value="activity" label="活跃方向" /><ElOption value="growth" label="升温方向" />
              </ElSelect>
              <p v-if="!trending.length" class="explore-empty">该范围暂无{{ order === 'growth' ? '可排名的升温' : '有论文的' }}方向。</p>
              <ul v-else class="explore-direction-list">
                <li v-for="item in trending" :key="item.topic.topic_no">
                  <button type="button" :aria-pressed="selected === item.topic.topic_no && !point" @click="pick({ topic:item.topic.topic_no })">
                    <span>{{ item.topic.label }}</span><span>{{ order === 'growth' ? delta(item.delta_pp) : number(item.count) + '篇' }}</span>
                  </button>
                </li>
              </ul>
            </section>
          </aside>
        </div>

        <details class="explore-surface explore-details">
          <summary>统计依据<span v-if="limited.length"> · 有限制提示</span></summary>
          <p>{{ stats.denominator }}</p>
          <p v-if="limited.length">{{ limited.join('。') }}。</p>
          <p v-if="stats.ranking_rules">活跃方向按本期篇数取前{{ stats.ranking_rules.active_top }}，至少{{ stats.ranking_rules.active_min_count }}篇。升温方向要求两期各至少{{ stats.ranking_rules.rising_min_count }}篇，且占比增加至少{{ stats.ranking_rules.rising_min_delta_pp }}个百分点。</p>
          <p v-if="stats.input_count != null">分析输入 {{ number(stats.input_count) }} 篇<span v-if="stats.unknown_month_count != null"> · 月份待核对 {{ number(stats.unknown_month_count) }} 篇</span><span v-if="stats.excluded_count != null"> · 类型排除 {{ number(stats.excluded_count) }} 篇</span></p>
          <p v-if="stats.frozen_at">统计快照 {{ typeof stats.frozen_at === 'number' ? new Date(stats.frozen_at * 1000).toLocaleString('zh-CN') : stats.frozen_at }}</p>
          <p>{{ stats.note }}</p>
        </details>
      </template>

      <details v-if="catalog?.items.length" class="explore-surface explore-details">
        <summary>浏览全部系统论文集</summary>
        <section v-for="entry in catalog.items" :key="entry.series.id" class="explore-library">
          <h2>{{ entry.series.name }}</h2>
          <p>{{ entry.job.params.year_from }}–{{ entry.job.params.year_to }}年</p>
          <ul>
            <li v-for="item in entry.topics" :key="item.topic_no">
              <div><a :href="hash('system-collection',{series:entry.series.id,release:entry.job.id,topic:String(item.topic_no)})">{{ item.label }}</a>
                <p v-if="item.summary">{{ item.summary }}</p><p v-else-if="item.keywords.length">{{ item.keywords.join('、') }}</p></div>
              <span>{{ number(item.member_count) }}篇</span>
            </li>
          </ul>
        </section>
      </details>
    </section>

    <ElDrawer v-model="drawerOpen" title="论文详情" direction="rtl" size="min(100%, 680px)" append-to-body destroy-on-close
      class="workbench-drawer" modal-class="workbench-drawer-overlay">
      <PaperReading v-if="paper" :key="paper.paper_id" :paper="paper" :reading="context.reading" />
    </ElDrawer>
  </ElConfigProvider>
</template>
