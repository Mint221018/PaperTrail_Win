<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { ElButton, ElCheckbox, ElConfigProvider, ElDrawer, ElEmpty, ElOption, ElSelect } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { Filter, Search } from '@element-plus/icons-vue'
import MatchText from './MatchText.vue'
import PaperReading from './PaperReading.vue'
import CollectionCreateForm from './CollectionCreateForm.vue'
import SearchFilterPanel from './SearchFilterPanel.vue'
import { externalUrl } from './reading-links'
import type { Badge, Filters, Paper, SearchContext } from './search-types'

const { context } = defineProps<{ context: SearchContext }>()
const { result, filters, options, navigate, paginate, topicLabel } = context
const draft = ref({ ...filters, match: filters.match || 'all', field: filters.field || 'all' })
const input = ref<HTMLInputElement>()
const selected = ref([...context.selection])
const target = ref(context.targetId)
const saving = ref(false)
const saveError = ref('')
const jumpError = ref('')
const pageSize = 10
const page = Math.floor(result.offset / pageSize) + 1
const totalPages = Math.ceil(result.total / pageSize)
const pageInput = ref(String(Math.min(page, totalPages || 1)))

const names = {
  year_from: '起年', year_to: '止年', topic: '主题', ccf: 'CCF', venue: '场所', field: '字段', match: '匹配',
} as const
const narrowFields = (Object.keys(names) as (keyof typeof names)[]).filter(key =>
  filters[key] && !(['field', 'match'].includes(key) && filters[key] === 'all'))
const matched = Object.entries(result.matched_facets ?? {}).filter(([, buckets]) => buckets.length)
const categoryFacets = result.facets.some(facet => facet.value !== '__missing__') ? result.facets.slice(0, 6) : []
const facetNames = { year: '发表年份', topic: '研究主题', ccf: 'CCF等级' }
const backendName = result.result_backend === 'opensearch' ? 'OpenSearch' : 'SQLite'
const sourceLinks = new Map(result.items.map(paper => [paper.paper_id, externalUrl(paper.source_record_id)]))
const rows = result.items.map(paper => {
  const badges = context.paperBadges(paper)
  return {
    paper,
    topic: badges[0],
    hot: badges[1],
    citation: badges[2],
    ccf: badges[3],
  }
})

type Drawer = { kind: 'paper'; paper: Paper }
  | { kind: 'signals'; paper: Paper; badges: Badge[] }
  | { kind: 'create' | 'filters' }

const drawer = shallowRef<Drawer>()
const drawerOpen = ref(false)
const drawerTitles = { paper: '论文详情', signals: '分类与标签依据', create: '新建论文集', filters: '筛选论文' }
const narrowMedia = matchMedia('(max-width: 720px)')
const narrow = ref(narrowMedia.matches)

function openDrawer(panel: Drawer) {
  drawer.value = panel
  drawerOpen.value = true
}

function updateLayout(event: MediaQueryListEvent) {
  narrow.value = event.matches
  if (!narrow.value && drawer.value?.kind === 'filters') drawerOpen.value = false
}

onMounted(() => {
  narrowMedia.addEventListener('change', updateLayout)
  if (input.value) input.value.after(context.attachSuggestions(input.value, 'title', 'workbench-title-suggestions', () => draft.value.backend))
})
onBeforeUnmount(() => narrowMedia.removeEventListener('change', updateLayout))

function submitSearch() {
  navigate({ ...draft.value, offset: 0 })
}

function title(paper: Paper) {
  return paper.title?.trim() || '题名待补充'
}

function clearFilters() {
  const cleared = Object.fromEntries(Object.keys(filters).map(key => [key, ''])) as Filters
  navigate({ ...cleared, offset: 0 })
}

function appliedLabel(key: keyof typeof names) {
  const value = filters[key]
  if (key === 'topic') return topicLabel(value)
  if (key === 'ccf' && value !== 'unconfirmed') return `CCF ${value}类`
  if (key === 'field' || key === 'ccf' || key === 'match') {
    return options[key].find(([option]) => option === value)?.[1] ?? value
  }
  return value
}

function facetLabel(field: string, value: string) {
  if (field === 'topic') return topicLabel(value)
  if (field === 'ccf') return value === 'unconfirmed' ? 'CCF未匹配' : `CCF ${value}类`
  return value + '年'
}

function filterFacet(field: string, value: string) {
  navigate(field === 'year' ? { year_from: value, year_to: value, offset: 0 } : { [field]: value, offset: 0 })
}

function selectPaper(id: string, checked: boolean) {
  selected.value = checked ? [...new Set([...selected.value, id])] : selected.value.filter(value => value !== id)
  context.setSelection(selected.value)
  saveError.value = ''
}

function jump() {
  const value = pageInput.value.trim()
  const nextPage = Number(value)
  if (!/^[1-9]\d*$/.test(value) || !Number.isSafeInteger(nextPage) || nextPage > totalPages) {
    jumpError.value = `请输入1至${totalPages}之间的整数页码。`
    return
  }
  jumpError.value = ''
  if (page !== nextPage) paginate((nextPage - 1) * pageSize, true)
}

async function save() {
  saving.value = true
  saveError.value = ''
  try {
    await context.save([...selected.value], target.value)
  } catch (error) {
    saveError.value = error instanceof Error ? error.message : '加入论文集失败，请重试。'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <ElConfigProvider :locale="zhCn" :empty-values="[undefined, null]">
    <section class="workbench-search">
      <header class="workbench-heading">
        <h1>论文检索</h1>
        <p>按关键词、研究主题与发表信息查找论文。</p>
      </header>

      <form id="workbench-query" class="workbench-surface workbench-query" @submit.prevent="submitSearch">
        <input ref="input" v-model="draft.q" type="search" maxlength="200" aria-label="检索关键词"
          placeholder="输入关键词或 DOI，连续短语加双引号">
        <ElButton type="primary" :icon="Search" native-type="submit">检索论文</ElButton>
        <ElButton v-if="narrow" :icon="Filter" @click="openDrawer({ kind: 'filters' })">筛选</ElButton>
      </form>

      <div class="workbench-grid">
        <SearchFilterPanel v-if="!narrow" v-model="draft" :context="context"
          class="workbench-surface workbench-filters" @clear="clearFilters" @apply="submitSearch" />

        <div class="workbench-results">
          <section class="workbench-surface" aria-label="检索结果">
            <div class="workbench-result-top">
              <div>
                <span><strong>{{ result.total.toLocaleString('zh-CN') }}</strong> 篇论文</span>
                <span class="workbench-backend">{{ backendName }} · {{ context.sortLabel }} · 每页10篇</span>
              </div>
              <ElSelect :model-value="filters.sort" aria-label="结果排序" class="workbench-sort"
                :placeholder="options.sort[0][1]" @change="sort => navigate({ sort, offset: 0 })">
                <ElOption v-for="[value, label] in options.sort" :key="value" :value="value" :label="label" />
              </ElSelect>
            </div>

            <div v-if="narrowFields.length" class="workbench-chips" aria-label="已生效筛选">
              <span>已筛选</span>
              <ElButton v-for="key in narrowFields" :key="key" size="small" plain
                @click="navigate({ [key]: '', offset: 0 })">{{ names[key] }}：{{ appliedLabel(key) }} ×</ElButton>
            </div>

            <div v-if="context.backendNotice || (result.engine === 'literal_fallback' && result.index_status && !result.index_status.ready)" class="workbench-notice" role="status">
              <p v-if="context.backendNotice">{{ context.backendNotice }}</p>
              <p v-if="result.engine === 'literal_fallback' && result.index_status && !result.index_status.ready">本地索引正在建立或同步，当前使用字面检索。</p>
            </div>

            <div v-if="result.query_expansion?.length || matched.length || categoryFacets.length" class="workbench-evidence">
              <details v-if="result.query_expansion?.length" class="workbench-more">
                <summary>已扩展同义术语</summary>
                <p v-for="item in result.query_expansion" :key="item.term">{{ item.term }} → {{ item.alternatives.map(group => group.join(' / ')).join(' ＋ ') }}</p>
              </details>
              <details v-if="matched.length" class="workbench-more">
                <summary>本次结果的分布</summary>
                <section v-for="[field, buckets] in matched" :key="field" class="workbench-facet">
                  <h3>{{ facetNames[field as keyof typeof facetNames] }}</h3>
                  <div class="workbench-chips">
                    <ElButton v-for="bucket in buckets.slice(0, 10)" :key="bucket.value" size="small" plain
                      @click="filterFacet(field, bucket.value)">{{ facetLabel(field, bucket.value) }} · {{ bucket.count }}</ElButton>
                  </div>
                </section>
              </details>
              <details v-if="categoryFacets.length" class="workbench-more">
                <summary>按研究主题寻找论文</summary>
                <div class="workbench-chips">
                  <ElButton v-for="facet in categoryFacets" :key="facet.value" size="small" plain
                    @click="filterFacet('topic', facet.value)">{{ topicLabel(facet.label || facet.value) }} · {{ facet.count }}</ElButton>
                </div>
              </details>
            </div>

            <ElEmpty v-if="!rows.length" description="本库没有匹配结果">
              <ElButton @click="clearFilters">清空筛选</ElButton>
            </ElEmpty>
            <table v-else class="workbench-table">
              <thead><tr>
                <th scope="col" class="workbench-check"><span class="workbench-visually-hidden">选择</span></th>
                <th scope="col">论文</th>
                <th scope="col" class="workbench-venue">发表场所 / 年份</th>
                <th scope="col" class="workbench-ccf">CCF等级</th>
                <th scope="col" class="workbench-cited">被引</th>
              </tr></thead>
              <tbody>
                <tr v-for="{ paper, topic, hot, ccf, citation } in rows" :key="paper.paper_id">
                  <td class="workbench-check">
                    <ElCheckbox :model-value="selected.includes(paper.paper_id)" :aria-label="'选择论文：' + title(paper)"
                      @change="value => selectPaper(paper.paper_id, value === true)" />
                  </td>
                  <td>
                    <button type="button" class="workbench-title" @click="openDrawer({ kind: 'paper', paper })">
                      <MatchText :fragments="paper.search_match?.title" :fallback="title(paper)" />
                    </button>
                    <p class="workbench-card-meta">{{ paper.venue || '发表场所待补充' }} · {{ paper.year || '年份暂缺' }} · {{ ccf.text }} · {{ citation.text }}</p>
                    <div class="workbench-badges">
                      <span :title="topic.reason">{{ topic.text }}</span>
                      <template v-if="!hot.detailOnly">
                        <a v-if="hot.href" :href="hot.href" :title="hot.reason">{{ hot.text }}</a>
                        <span v-else :title="hot.reason">{{ hot.text }}</span>
                      </template>
                    </div>
                    <p v-if="paper.search_match?.mode === 'keywords'" class="workbench-match">
                      {{ paper.search_match.reason }}
                      <template v-if="paper.search_match.authors?.length"> · <MatchText :fragments="paper.search_match.authors" /></template>
                    </p>
                    <p class="workbench-excerpt"><MatchText :fragments="paper.search_match?.excerpt" :fallback="paper.abstract || '摘要暂缺，可以查看来源信息。'" /></p>
                    <div class="workbench-links">
                      <ElButton link type="primary" @click="openDrawer({ kind: 'paper', paper })">查看详情</ElButton>
                      <a :href="'#graph?paper=' + encodeURIComponent(paper.paper_id)">引用关系</a>
                      <ElButton link type="primary" @click="openDrawer({ kind: 'signals', paper, badges: context.paperBadges(paper) })">标签依据</ElButton>
                      <a v-if="sourceLinks.get(paper.paper_id)" :href="sourceLinks.get(paper.paper_id)" target="_blank" rel="noopener noreferrer">来源 ↗</a>
                      <span v-else>来源链接待补充</span>
                    </div>
                  </td>
                  <td class="workbench-venue">{{ paper.venue || '发表场所待补充' }}<br><span>{{ paper.year || '年份暂缺' }}</span></td>
                  <td class="workbench-ccf" :title="ccf.reason">{{ ccf.text }}</td>
                  <td class="workbench-cited" :title="citation.reason">{{ citation.text }}</td>
                </tr>
              </tbody>
            </table>

            <nav v-if="totalPages" class="workbench-pagination" aria-label="论文结果分页">
              <ElButton :disabled="page <= 1" @click="paginate(result.offset - pageSize)">上一页</ElButton>
              <span>第{{ page }}/{{ totalPages }}页</span>
              <ElButton :disabled="page >= totalPages" @click="paginate(result.offset + pageSize)">下一页</ElButton>
              <form novalidate @submit.prevent="jump">
                <label for="workbench-jump">跳至</label>
                <input id="workbench-jump" v-model="pageInput" inputmode="numeric" aria-label="跳转页码">
                <ElButton native-type="submit">跳转</ElButton>
              </form>
              <span v-if="jumpError" class="workbench-error" role="alert">{{ jumpError }}</span>
            </nav>
          </section>

          <section class="workbench-surface workbench-collections" aria-label="整理到论文集">
            <div>
              <h2>整理到论文集</h2>
              <p aria-live="polite">已选择{{ selected.length }}篇 · 翻页保留选择</p>
            </div>
            <ElSelect v-model="target" :empty-values="[null, undefined, '']" aria-label="目标论文集" placeholder="请选择论文集"
              :disabled="saving" @change="context.setTarget">
              <ElOption v-for="collection in context.collections" :key="collection.id" :value="String(collection.id)"
                :label="collection.name + ' · ' + (collection.active_branch_name || '主线')" />
            </ElSelect>
            <ElButton type="primary" :loading="saving" :disabled="!target || !selected.length" @click="save">加入论文集</ElButton>
            <ElButton :disabled="!target" @click="context.openTarget">查看选定论文集</ElButton>
            <ElButton @click="openDrawer({ kind: 'create' })">新建论文集</ElButton>
            <p v-if="saveError" class="workbench-error" role="alert">{{ saveError }}</p>
          </section>
        </div>
      </div>
    </section>
    <ElDrawer v-model="drawerOpen" direction="rtl" size="min(100%, 680px)" append-to-body destroy-on-close modal-class="workbench-drawer-overlay"
      class="workbench-drawer" :title="drawer ? drawerTitles[drawer.kind] : ''">
      <PaperReading v-if="drawer?.kind === 'paper'" :key="drawer.paper.paper_id" :paper="drawer.paper" :reading="context.reading" />
      <CollectionCreateForm v-else-if="drawer?.kind === 'create'" :create="context.reading.createCollection" />
      <SearchFilterPanel v-else-if="drawer?.kind === 'filters' && narrow" v-model="draft" :context="context" in-drawer
        @clear="clearFilters" @apply="submitSearch" />
      <article v-else-if="drawer?.kind === 'signals'" class="workbench-reading">
        <div class="workbench-reading-heading"><h2>{{ title(drawer.paper) }}</h2></div>
        <div v-for="badge in drawer.badges" :key="badge.text" class="workbench-reading-section">
          <h3>{{ badge.text }}</h3>
          <p>{{ badge.reason }}</p>
          <a v-if="badge.href" :href="badge.href">查看对应方向的论文</a>
        </div>
        <p class="workbench-reading-section workbench-reading-muted">
          CCF目录版本 {{ drawer.paper.signals?.ccf?.edition || '未加载' }} · 等级按发表场所匹配。
          <a v-if="externalUrl(drawer.paper.signals?.ccf?.source_url)"
            :href="externalUrl(drawer.paper.signals?.ccf?.source_url)" target="_blank" rel="noopener noreferrer">查看CCF目录说明 ↗</a>
        </p>
      </article>
    </ElDrawer>
  </ElConfigProvider>
</template>
