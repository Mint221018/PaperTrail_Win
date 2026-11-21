<script setup lang="ts">
import { computed, onMounted, reactive, ref, shallowRef } from 'vue'
import { ElButton, ElConfigProvider, ElDrawer, ElEmpty } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import PaperReading from '../PaperReading.vue'
import SystemAdoptForm from './SystemAdoptForm.vue'
import type { Scope, SystemContext, SystemPage, TopicPaper } from './types'

const { context } = defineProps<{ context: SystemContext }>()
const page = shallowRef<SystemPage>()
const filters = shallowRef<Scope>({ ...context.initialWindow })
const draft = reactive({ q: '', sort: 'relevance', year_from: '', year_to: '' })
const loading = ref(false)
const error = ref('')
const selectionError = ref('')
const selected = reactive(new Set<string>())
const paper = shallowRef<TopicPaper>()
const reading = ref(false)
const adopting = ref(false)
const adoption = shallowRef<{ page: SystemPage; selected: string[] | null }>()
let revision = 0
let lastOffset = 0

const years = computed(() => {
  const result = page.value
  if (!result || result.stats_run || !result.job.manifest?.frozen_member_years) return []
  const { year_from, year_to } = result.job.params
  return year_from < year_to ? Array.from({ length: year_to - year_from + 1 }, (_, index) => year_from + index) : []
})

async function load(offset: number, nextFilters = filters.value) {
  const request = ++revision
  lastOffset = offset
  loading.value = true
  error.value = ''
  try {
    const result = await context.read(nextFilters, offset)
    if (request !== revision) return
    if (!page.value) {
      draft.year_from = String(result.year_from)
      draft.year_to = String(result.year_to)
    }
    page.value = result
  } catch (problem) {
    if (request === revision) error.value = problem instanceof Error ? problem.message : '暂时无法读取论文。'
  } finally {
    if (request === revision) loading.value = false
  }
}

function apply() {
  if (years.value.length && Number(draft.year_from) > Number(draft.year_to)) {
    selectionError.value = '开始年份应早于或等于结束年份。'
    return
  }
  selected.clear()
  selectionError.value = ''
  filters.value = {
    ...context.initialWindow, q: draft.q.trim(), sort: draft.sort,
    ...(years.value.length ? { year_from: draft.year_from, year_to: draft.year_to } : {}),
  }
  load(0)
}

function select(id: string, event: Event) {
  const input = event.currentTarget as HTMLInputElement
  selectionError.value = ''
  if (!input.checked) selected.delete(id)
  else if (selected.size < 500) selected.add(id)
  else {
    input.checked = false
    selectionError.value = '一次最多选择500篇。'
  }
}

function openAdoption(all: boolean) {
  if (!page.value) return
  adoption.value = { page: page.value, selected: all ? null : [...selected] }
  adopting.value = true
}

function openPaper(item: TopicPaper) {
  paper.value = item
  reading.value = true
}

onMounted(() => load(0))
</script>

<template>
  <ElConfigProvider :locale="zhCn">
    <section class="collection-workbench" :aria-busy="loading">
      <a class="collection-text-link collection-back" :href="context.back">← 返回选题探索</a>
      <header class="collection-workbench-heading">
        <div>
          <h1>{{ page?.topic.label || '系统论文集' }}</h1>
          <p v-if="page">{{ page.series.name }} · {{ context.range(page.job) }}</p>
        </div>
      </header>
      <section v-if="page" class="workbench-surface collection-topic">
        <p v-if="page.topic.summary" class="collection-summary">{{ page.topic.summary }}</p>
        <ul v-if="page.topic.keywords.length" class="collection-keywords" aria-label="归组关键词">
          <li v-for="keyword in page.topic.keywords" :key="keyword">{{ keyword }}</li>
        </ul>
        <form class="collection-filters" :class="{ 'collection-filters-simple': !years.length }" aria-label="筛选主题论文" @submit.prevent="apply">
          <label>题名关键词<input v-model="draft.q" type="search" maxlength="120" placeholder="在此方向内搜索"></label>
          <template v-if="years.length">
            <label>开始年份<select v-model="draft.year_from" aria-label="开始年份"><option v-for="year in years" :key="year" :value="String(year)">{{ year }}年</option></select></label>
            <label>结束年份<select v-model="draft.year_to" aria-label="结束年份"><option v-for="year in years" :key="year" :value="String(year)">{{ year }}年</option></select></label>
          </template>
          <label>排序<select v-model="draft.sort" aria-label="排序">
            <option value="relevance">主题相关度</option><option value="newest">发表年份</option>
          </select></label>
          <ElButton type="primary" native-type="submit" :loading="loading">应用筛选</ElButton>
        </form>
      </section>
      <p v-if="loading && !page" class="collection-status" role="status">正在读取论文…</p>
      <div v-else-if="error" class="workbench-surface collection-status" role="alert">
        <p>{{ error }}</p><ElButton @click="load(lastOffset)">重试读取</ElButton>
      </div>
      <section v-else-if="page" class="workbench-surface collection-table-surface">
        <div class="collection-results-heading">
          <strong>{{ page.total.toLocaleString('zh-CN') }} 篇论文</strong>
          <span v-if="loading" role="status">正在读取论文…</span>
          <span v-else>{{ context.window(page) }}<template v-if="filters.q"> · 题名包含「{{ filters.q }}」</template></span>
        </div>
        <table v-if="page.items.length" class="collection-table system-collection-table" aria-label="方向论文">
          <thead><tr><th scope="col" aria-label="选择"></th><th scope="col">论文</th><th scope="col">时间</th><th scope="col">操作</th></tr></thead>
          <tbody>
            <tr v-for="item in page.items" :key="item.paper_id">
              <td><input type="checkbox" :aria-label="'选择 ' + item.title" :checked="selected.has(item.paper_id)" :disabled="loading"
                @change="select(item.paper_id, $event)"></td>
              <td>
                <button class="collection-title-link" type="button" @click="openPaper(item)">{{ item.title }}</button>
                <p>{{ item.venue || '场所待补' }}</p>
                <p class="collection-mobile-meta">{{ item.analysis_month || item.year || item.analysis_year || '年份待补' }}</p>
              </td>
              <td>{{ item.analysis_month || item.year || item.analysis_year || '年份待补' }}
                <p v-if="item.year && item.analysis_year && item.year !== item.analysis_year">归组年份 {{ item.analysis_year }}</p>
              </td>
              <td>
                <ElButton text @click="openPaper(item)">查看详情</ElButton>
                <a class="collection-text-link" :href="'#graph?paper=' + encodeURIComponent(item.paper_id)">引用关系</a>
              </td>
            </tr>
          </tbody>
        </table>
        <ElEmpty v-else description="没有符合条件的论文。试试调整题名关键词或年份。"><template #image><span /></template></ElEmpty>
        <nav v-if="page.total" class="collection-pagination" aria-label="论文分页">
          <span>{{ page.offset + 1 }}–{{ page.offset + page.items.length }} ／ {{ page.total.toLocaleString('zh-CN') }}</span>
          <ElButton :disabled="loading || !page.offset" @click="load(Math.max(0, page.offset - page.limit))">上一页</ElButton>
          <ElButton :disabled="loading || page.offset + page.items.length >= page.total" @click="load(page.offset + page.limit)">下一页</ElButton>
        </nav>
      </section>
      <div v-if="page" class="workbench-surface collection-actions">
        <div>
          <strong aria-live="polite">已选 {{ selected.size }} 篇</strong>
          <p v-if="selectionError" class="collection-error" role="alert">{{ selectionError }}</p>
          <p v-else-if="filters.q">可勾选搜索结果后收藏。</p>
          <p v-else-if="page.total > 10000">范围超过 10,000 篇，可缩小年份或勾选收藏。</p>
        </div>
        <div class="collection-drawer-actions">
          <ElButton type="primary" :disabled="!selected.size || loading || Boolean(error)" @click="openAdoption(false)">加入已选论文</ElButton>
          <ElButton :disabled="loading || Boolean(error) || !page.total || page.total > 10000 || Boolean(filters.q)"
            @click="openAdoption(true)">加入本时间范围全部论文</ElButton>
        </div>
      </div>
      <ElDrawer v-model="reading" class="workbench-drawer" modal-class="workbench-drawer-overlay" title="论文详情"
        size="min(720px, 100vw)" append-to-body destroy-on-close>
        <PaperReading v-if="paper" :key="paper.paper_id" :paper="paper" :reading="context.reading" />
      </ElDrawer>
      <ElDrawer v-model="adopting" class="workbench-drawer" modal-class="workbench-drawer-overlay" title="加入我的论文集"
        size="min(480px, 100vw)" append-to-body destroy-on-close>
        <SystemAdoptForm v-if="adoption" :context="context" v-bind="adoption" />
      </ElDrawer>
    </section>
  </ElConfigProvider>
</template>
