<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  ElButton, ElCheckbox, ElConfigProvider, ElDrawer, ElEmpty, ElIcon, ElInput,
  ElOption, ElPagination, ElRadioButton, ElRadioGroup, ElSelect, ElTable, ElTableColumn, ElTag,
} from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import {
  ArrowRight, Collection, Compass, Document, Operation, Plus, Search, Setting,
} from '@element-plus/icons-vue'
import { initialFilters, monthlyCounts, papers, tasks, type Paper } from './fixtures'
import PaperDetail from './PaperDetail.vue'
import SearchFilters from './SearchFilters.vue'

const styles = [
  { value: 'library', label: 'A · 研究阅览' },
  { value: 'workbench', label: 'B · 紧凑工作台' },
  { value: 'reader', label: 'C · 双栏阅读' },
] as const

type Style = (typeof styles)[number]['value']
type StatusTag = 'success' | 'warning' | 'info'

const pages = [
  { value: 'explore', label: '选题探索', icon: Compass },
  { value: 'search', label: '论文检索', icon: Search },
  { value: 'collection', label: '我的论文集', icon: Collection },
  { value: 'admin', label: '管理工作台', icon: Setting },
] as const

type Page = (typeof pages)[number]['value']

const style = ref<Style>('library')
const screen = ref<Page>('search')
const filters = ref(initialFilters())
const draft = ref('')
const query = ref('')
const sort = ref('default')
const currentPage = ref(1)
const pageSize = 4
const checked = ref<number[]>([])
const saved = ref<number[]>([5])
const message = ref('')
const focusedId = ref(1)
const drawerOpen = ref(false)
const activeMonth = ref(monthlyCounts[monthlyCounts.length - 1])
const openedTask = ref<(typeof tasks)[number]>()
const taskOpen = ref(false)

const matches = computed(() => {
  const terms = query.value.toLowerCase().split(/\s+/).filter(Boolean)
  const { domain, tier, year } = filters.value
  const result = papers.filter(paper => {
    const text = [paper.title, paper.authors, paper.venue, paper.summary].join(' ').toLowerCase()
    return (!domain || paper.domain === domain) && (!tier || paper.tier === tier)
      && (!year || paper.year === year) && terms.every(term => text.includes(term))
  })
  if (sort.value === 'citations') return result.sort((left, right) => right.citations - left.citations)
  if (sort.value === 'year') return result.sort((left, right) => right.year - left.year)
  return result
})

const displayed = computed(() => {
  const start = (currentPage.value - 1) * pageSize
  return matches.value.slice(start, start + pageSize)
})
const activePaper = computed(() => papers.find(paper => paper.id === focusedId.value))
const savedPapers = computed(() => papers.filter(paper => saved.value.includes(paper.id)))
const pageLabel = computed(() => pages.find(page => page.value === screen.value)?.label)
const maxMonth = Math.max(...monthlyCounts.map(point => point.count))

watch(style, value => {
  document.documentElement.dataset.preset = value
  drawerOpen.value = false
}, { immediate: true })

watch([query, filters, sort], () => {
  currentPage.value = 1
  checked.value = []
  message.value = ''
}, { deep: true })

watch(displayed, rows => {
  if (rows.length && !rows.some(paper => paper.id === focusedId.value)) {
    focusedId.value = rows[0].id
  }
})

function openPage(value: Page) {
  screen.value = value
  drawerOpen.value = false
  message.value = ''
}

function runSearch() {
  query.value = draft.value.trim()
}

function resetFilters() {
  filters.value = initialFilters()
}

function inspect(id: number) {
  focusedId.value = id
  if (style.value !== 'reader' || screen.value !== 'search' || !matchMedia('(min-width: 1050px)').matches) {
    drawerOpen.value = true
  }
}

function toggleChecked(id: number, selected: boolean) {
  checked.value = selected ? [...new Set([...checked.value, id])] : checked.value.filter(value => value !== id)
  message.value = ''
}

function savePapers(ids: number[]) {
  const previous = saved.value.length
  saved.value = [...new Set([...saved.value, ...ids])]
  const added = saved.value.length - previous
  message.value = added ? `已加入 ${added} 篇论文` : '所选论文已在论文集中'
}

function saveSelection() {
  savePapers(checked.value)
  checked.value = []
}

function saveOne(paper: Paper) {
  savePapers([paper.id])
}

function removePaper(paper: Paper) {
  saved.value = saved.value.filter(id => id !== paper.id)
  message.value = '已从论文集移除 1 篇论文'
}

function statusType(status: string): StatusTag {
  if (status === '已完成') return 'success'
  if (status === '待复核') return 'warning'
  return 'info'
}

function showTask(id: string) {
  openedTask.value = tasks.find(task => task.id === id)
  taskOpen.value = true
}
</script>

<template>
  <ElConfigProvider :locale="zhCn">
    <header class="preview-bar">
      <div class="preview-label">
        <ElIcon><Operation /></ElIcon>
        <span>前端风格预览</span>
      </div>
      <ElRadioGroup v-model="style" size="small" aria-label="选择预览风格" class="preset-switch">
        <ElRadioButton v-for="item in styles" :key="item.value" :value="item.value">
          {{ item.label }}
        </ElRadioButton>
      </ElRadioGroup>
      <span class="sample-label">示例数据</span>
    </header>

    <div class="app-shell">
      <header class="app-nav">
        <div class="brand">
          <span class="brand-mark"><ElIcon><Collection /></ElIcon></span>
          <div class="brand-name"><strong>文海问津</strong><span>PaperTrail</span></div>
        </div>
        <nav aria-label="主导航" class="app-links">
          <button
            v-for="item in pages"
            :key="item.value"
            :class="{ 'nav-active': screen === item.value }"
            :aria-current="screen === item.value ? 'page' : undefined"
            @click="openPage(item.value)"
          >
            <ElIcon><component :is="item.icon" /></ElIcon>
            <span>{{ item.label }}</span>
          </button>
        </nav>
      </header>

      <main class="workspace">
        <header class="page-header">
          <div>
            <h1>{{ pageLabel }}</h1>
            <p v-if="screen === 'search'">按关键词、发表年份和 CCF 等级查找论文。</p>
            <p v-else-if="screen === 'explore'">浏览每月收录量和示例数据的方向分布。</p>
            <p v-else-if="screen === 'collection'">生成式检索 · {{ savedPapers.length }} 篇论文</p>
            <p v-else>查看数据更新、索引同步与资料补全任务。</p>
          </div>
        </header>

        <template v-if="screen === 'search'">
          <div class="search-panel surface">
            <form class="search-form" @submit.prevent="runSearch">
              <ElInput
                v-model="draft"
                clearable
                :prefix-icon="Search"
                aria-label="检索关键词"
                placeholder="输入题名、作者或关键词，例如 retrieval"
                @clear="query = ''"
              />
              <ElButton type="primary" native-type="submit">检索论文</ElButton>
            </form>
            <SearchFilters v-if="style !== 'workbench'" v-model="filters" @reset="resetFilters" />
          </div>

          <div class="result-layout">
            <aside v-if="style === 'workbench'" class="surface filter-aside" aria-label="检索筛选">
              <h2>筛选论文</h2>
              <SearchFilters v-model="filters" @reset="resetFilters" />
            </aside>

            <section class="surface results" aria-label="检索结果">
              <div class="results-toolbar">
                <div class="results-count">
                  <strong>{{ matches.length }}</strong> 篇论文
                  <span v-if="query" class="query-label">“{{ query }}”</span>
                </div>
                <ElSelect v-model="sort" class="sort" aria-label="结果排序">
                  <ElOption label="默认排序" value="default" />
                  <ElOption label="发表年份" value="year" />
                  <ElOption label="被引次数" value="citations" />
                </ElSelect>
              </div>

              <ElEmpty v-if="!displayed.length" description="没有符合条件的论文">
                <ElButton @click="draft = ''; query = ''; resetFilters()">清空检索条件</ElButton>
              </ElEmpty>

              <ElTable v-else-if="style === 'workbench'" :data="displayed" row-key="id" class="paper-table">
                <ElTableColumn width="48">
                  <template #default="{ row }">
                    <ElCheckbox
                      :model-value="checked.includes(row.id)"
                      :aria-label="'选择 ' + row.title"
                      @change="toggleChecked(row.id, $event === true)"
                    />
                  </template>
                </ElTableColumn>
                <ElTableColumn label="论文" min-width="235">
                  <template #default="{ row }">
                    <button class="title-link" @click="inspect(row.id)">{{ row.title }}</button>
                    <p class="table-authors">{{ row.authors }}</p>
                  </template>
                </ElTableColumn>
                <ElTableColumn prop="venue" label="发表场所" width="100" />
                <ElTableColumn prop="year" label="年份" width="72" />
                <ElTableColumn prop="tier" label="CCF等级" width="112" />
                <ElTableColumn prop="citations" label="被引" width="66" align="right" />
              </ElTable>

              <ul v-else class="paper-list">
                <li
                  v-for="paper in displayed"
                  :key="paper.id"
                  class="paper-row"
                  :class="{ 'paper-focused': style === 'reader' && focusedId === paper.id }"
                >
                  <ElCheckbox
                    :model-value="checked.includes(paper.id)"
                    :aria-label="'选择 ' + paper.title"
                    @change="toggleChecked(paper.id, $event === true)"
                  />
                  <div class="paper-body">
                    <button
                      class="title-link"
                      :aria-pressed="style === 'reader' ? focusedId === paper.id : undefined"
                      @click="inspect(paper.id)"
                    >{{ paper.title }}</button>
                    <p class="paper-meta">{{ paper.authors }} <span>·</span> {{ paper.venue }} <span>·</span> {{ paper.year }}</p>
                    <p class="paper-summary">{{ paper.summary }}</p>
                    <div class="paper-labels">
                      <span class="paper-domain">{{ paper.domain }}</span>
                      <span>{{ paper.tier }}</span>
                      <span>被引 {{ paper.citations }} 次</span>
                    </div>
                  </div>
                </li>
              </ul>

              <div v-if="matches.length" class="pagination">
                <ElPagination
                  v-model:current-page="currentPage"
                  :page-size="pageSize"
                  :total="matches.length"
                  :pager-count="5"
                  layout="prev, pager, next, jumper"
                  small
                />
              </div>
              <div class="selection-bar">
                <p aria-live="polite">{{ message || `已选择 ${checked.length} 篇` }}</p>
                <ElButton type="primary" plain :disabled="!checked.length" :icon="Plus" @click="saveSelection">
                  加入论文集
                </ElButton>
              </div>
            </section>

            <aside v-if="style === 'library'" class="surface collection-aside">
              <h2>加入论文集</h2>
              <p class="collection-name"><ElIcon><Collection /></ElIcon> 生成式检索</p>
              <p class="muted" aria-live="polite">{{ message || `已选择 ${checked.length} 篇 · 翻页保留选择` }}</p>
              <ElButton type="primary" :disabled="!checked.length" :icon="Plus" @click="saveSelection">
                加入所选论文
              </ElButton>
              <ElButton text :icon="ArrowRight" @click="openPage('collection')">查看论文集</ElButton>
            </aside>

            <aside v-if="style === 'reader' && displayed.length && activePaper" class="surface reading-panel" aria-label="论文详情">
              <PaperDetail :paper="activePaper" :saved="saved.includes(activePaper.id)" @save="saveOne" />
            </aside>
          </div>
        </template>

        <template v-else-if="screen === 'explore'">
          <div class="explore-layout">
            <section class="surface chart" aria-label="月度论文量">
              <div class="section-title"><h2>月度论文量</h2><span class="muted">2026 年 5–10 月</span></div>
              <div class="chart-bars">
                <button
                  v-for="point in monthlyCounts"
                  :key="point.month"
                  type="button"
                  :class="{ 'month-active': activeMonth.month === point.month }"
                  :aria-label="point.month + '，' + point.count + ' 篇'"
                  :aria-pressed="activeMonth.month === point.month"
                  @focus="activeMonth = point"
                  @pointerenter="activeMonth = point"
                  @click="activeMonth = point"
                >
                  <span class="bar-area"><span class="bar" :style="{ height: (100 * point.count / maxMonth) + '%' }"></span></span>
                  <span class="month">{{ point.month.slice(5) }}月</span>
                </button>
              </div>
              <p class="chart-readout" aria-live="polite">{{ activeMonth.month }} <strong>{{ activeMonth.count }} 篇</strong></p>
            </section>
            <section class="surface direction-panel">
              <div class="section-title"><h2>示例论文按方向分布</h2></div>
              <button v-for="domain in ['信息系统', '人工智能', '计算机网络与通信'] as const" :key="domain"
                @click="filters = { ...initialFilters(), domain }; draft = ''; query = ''; openPage('search')">
                <span>{{ domain }}</span>
                <span>{{ papers.filter(paper => paper.domain === domain).length }} 篇 <ElIcon><ArrowRight /></ElIcon></span>
              </button>
            </section>
          </div>
        </template>

        <section v-else-if="screen === 'collection'" class="surface secondary-page" aria-label="生成式检索论文集">
          <div class="section-title"><h2>生成式检索</h2><ElButton :icon="Search" @click="openPage('search')">查找论文</ElButton></div>
          <p v-if="message" class="secondary-note muted" role="status">{{ message }}</p>
          <ElEmpty v-if="!savedPapers.length" description="论文集暂为空" />
          <ul v-else class="saved-list">
            <li v-for="paper in savedPapers" :key="paper.id">
              <ElIcon><Document /></ElIcon>
              <div>
                <button class="title-link" @click="inspect(paper.id)">{{ paper.title }}</button>
                <p class="paper-meta">{{ paper.venue }} · {{ paper.year }}</p>
              </div>
              <ElButton text type="danger" @click="removePaper(paper)">移除</ElButton>
            </li>
          </ul>
        </section>

        <section v-else class="surface secondary-page" aria-label="任务列表">
          <div class="section-title"><h2>最近任务</h2><span class="muted">{{ tasks.length }} 项</span></div>
          <ElTable :data="tasks" row-key="id">
            <ElTableColumn prop="name" label="任务" min-width="185" />
            <ElTableColumn prop="scope" label="处理范围" min-width="180" />
            <ElTableColumn label="状态" width="105">
              <template #default="{ row }"><ElTag effect="light" :type="statusType(row.status)">{{ row.status }}</ElTag></template>
            </ElTableColumn>
            <ElTableColumn label="操作" width="95">
              <template #default="{ row }"><ElButton link type="primary" @click="showTask(row.id)">查看详情</ElButton></template>
            </ElTableColumn>
          </ElTable>
        </section>
      </main>
    </div>

    <ElDrawer v-model="drawerOpen" title="论文详情" size="min(100%, 500px)">
      <PaperDetail v-if="activePaper" :paper="activePaper" :saved="saved.includes(activePaper.id)" @save="saveOne" />
    </ElDrawer>
    <ElDrawer v-model="taskOpen" title="任务详情" size="min(100%, 460px)">
      <article v-if="openedTask" class="detail">
        <p class="detail-topic">{{ openedTask.id }}</p>
        <h2>{{ openedTask.name }}</h2>
        <p>{{ openedTask.scope }}</p>
        <ElTag :type="statusType(openedTask.status)">{{ openedTask.status }}</ElTag>
        <h3 class="task-result">执行结果</h3>
        <p>{{ openedTask.detail }}</p>
      </article>
    </ElDrawer>
  </ElConfigProvider>
</template>
