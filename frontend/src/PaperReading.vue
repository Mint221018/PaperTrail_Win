<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElButton, ElTabPane, ElTabs } from 'element-plus'
import PaperTaskForm from './PaperTaskForm.vue'
import { externalUrl, localPaperUrl } from './reading-links'
import type { PaperAction, PaperDetail, ReadingContext, ReadingPaper } from './reading-types'

const props = defineProps<{ paper: ReadingPaper; reading: ReadingContext }>()
const { reading } = props
const detail = ref<PaperDetail>()
const error = ref('')
const busy = ref(false)
const paging = ref<'references' | 'crossref'>()
const listError = ref('')
const tab = ref('summary')
const action = ref<PaperAction>()
let disposed = false

const paper = computed(() => detail.value?.paper || props.paper)
const original = computed(() => detail.value?.fulltext || {})
const publication = computed(() => detail.value?.publication || {})
const enrichment = computed(() => detail.value?.enrichment_status || [])
const authors = computed(() => {
  try {
    const names = typeof paper.value.authors === 'string' ? JSON.parse(paper.value.authors) : paper.value.authors
    return Array.isArray(names) && names.length ? names.join('、') : '作者信息待补全'
  } catch {
    return '作者信息待补全'
  }
})
const files = computed(() => [
  {
    label: '正式发表版', local: localPaperUrl(publication.value.local_url), url: externalUrl(publication.value.publication_url),
    link: reading.publicationLabel(publication.value),
    caption: reading.publicationCaption(publication.value, enrichment.value.find(item => item.stage === 'published')),
  },
  {
    label: 'arXiv预印本', local: localPaperUrl(original.value.local_url), url: externalUrl(original.value.pdf_url),
    link: 'arXiv来源',
    caption: reading.fulltextCaption(original.value, enrichment.value.find(item => item.stage === 'arxiv')),
  },
])

async function load() {
  busy.value = true
  error.value = ''
  try {
    detail.value = await reading.details(props.paper.paper_id)
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : '暂时无法读取论文详情'
  } finally {
    busy.value = false
  }
}

onMounted(load)
onBeforeUnmount(() => { disposed = true })

function graphUrl(id: string) {
  return '#graph?paper=' + encodeURIComponent(id)
}

function referenceUrl(reference: { target_paper_id?: string | null; target_source_id: string }) {
  return reference.target_paper_id ? graphUrl(reference.target_paper_id)
    : '#graph?source=' + encodeURIComponent(reference.target_source_id)
}

async function loadAll(kind: 'references' | 'crossref') {
  const result = detail.value
  if (!result) return
  paging.value = kind
  listError.value = ''
  try {
    if (kind === 'references') {
      while (!disposed && result.references.length < (result.reference_count ?? 0)) {
        const next = await reading.references(paper.value.paper_id, result.references.length, 100)
        if (!next.items.length) throw Error('参考文献列表已变化，请重新打开详情。')
        result.references.push(...next.items)
        if (next.total !== null) result.reference_count = next.total
        if (next.resolved !== undefined) result.references_resolved = next.resolved
      }
    } else if (result.crossref) {
      const entries = result.crossref
      while (!disposed && entries.items.length < (entries.total ?? 0)) {
        const next = await reading.crossref(paper.value.paper_id, entries.items.length)
        if (!next.items.length) throw Error('来源列表已变化，请重新打开详情。')
        entries.items.push(...next.items)
        if (next.total !== null) entries.total = next.total
      }
    }
  } catch (problem) {
    listError.value = problem instanceof Error ? problem.message : '列表读取失败，请重试。'
  } finally {
    paging.value = undefined
  }
}
</script>

<template>
  <article class="workbench-reading">
    <div class="workbench-reading-heading">
      <h2>{{ paper.title || '题名待补充' }}</h2>
      <p v-if="detail">{{ authors }}</p>
      <p>{{ paper.venue || '发表场所待补充' }}<template v-if="!detail && paper.year"> · {{ paper.year }}</template></p>
      <p v-if="detail">{{ reading.dateCaption(detail.date_quality) }}</p>
      <span v-if="paper.has_correction" class="workbench-reading-badge">书目已核对</span>
    </div>

    <p v-if="busy" class="workbench-reading-state" role="status">正在读取论文资料…</p>
    <div v-else-if="error" class="workbench-reading-state" role="alert">
      <p>{{ error }}</p>
      <ElButton @click="load">重试</ElButton>
    </div>

    <PaperTaskForm v-else-if="detail && action" :key="action" :paper="paper" :action="action" :reading="reading"
      @back="action = undefined" />

    <ElTabs v-else-if="detail" v-model="tab" class="workbench-reading-tabs" @tab-change="listError = ''">
      <ElTabPane label="概要" name="summary">
        <section class="workbench-reading-section">
          <h3>摘要</h3>
          <p class="workbench-abstract">{{ paper.abstract || '来源尚未提供可用摘要。' }}</p>
        </section>

        <section class="workbench-reading-section">
          <h3>论文原文</h3>
          <div class="workbench-file-grid">
            <div v-for="file in files" :key="file.label" class="workbench-file">
              <h4>{{ file.label }}</h4>
              <p>{{ file.caption }}</p>
              <a v-if="file.local" :href="file.local" target="_blank" rel="noopener">打开本地PDF ↗</a>
              <a v-if="file.url" :href="file.url" target="_blank" rel="noopener noreferrer">{{ file.link }} ↗</a>
            </div>
          </div>
        </section>

        <section class="workbench-reading-section">
          <h3>引用与反馈</h3>
          <div class="workbench-drawer-actions">
            <a class="el-button el-button--primary is-plain" :href="graphUrl(paper.paper_id)">查看引用图</a>
            <ElButton @click="action = 'outgoing'">补齐它引用的论文</ElButton>
            <ElButton @click="action = 'incoming'">补齐引用它的论文</ElButton>
            <ElButton link type="primary" @click="action = 'feedback'">反馈数据问题</ElButton>
            <ElButton v-if="reading.role === 'admin'" link type="primary" @click="action = 'enrich'">补全这篇论文</ElButton>
          </div>
        </section>
      </ElTabPane>

      <ElTabPane :label="detail.reference_count == null ? '参考文献' : '参考文献 ' + detail.reference_count"
        name="references" lazy>
        <section class="workbench-reading-section">
          <p class="workbench-reading-muted" aria-live="polite">{{ reading.referenceProgress(detail.reference_count, detail.references.length, detail.references_resolved) }}</p>
          <ol v-if="detail.references.length" class="workbench-reference-list">
            <li v-for="reference in detail.references" :key="reference.target_source_id">
              <div>
                <a v-if="externalUrl(reference.publication_url || reference.doi || reference.target_source_id)"
                  :href="externalUrl(reference.publication_url || reference.doi || reference.target_source_id)"
                  target="_blank" rel="noopener noreferrer">{{ reference.title || '书目信息暂缺，查看来源' }} ↗</a>
                <strong v-else>{{ reference.title || '书目信息暂缺' }}</strong>
                <p>{{ reading.referenceCaption(reference) }}</p>
                <a class="workbench-reference-graph" :href="referenceUrl(reference)">查看它的引用关系</a>
              </div>
            </li>
          </ol>
          <p v-if="listError" class="workbench-drawer-error" role="alert">{{ listError }}</p>
          <ElButton v-if="detail.references.length < (detail.reference_count ?? 0)" :loading="paging === 'references'"
            :disabled="Boolean(paging)" @click="loadAll('references')">显示全部参考文献</ElButton>
        </section>
      </ElTabPane>

      <ElTabPane label="来源与核对" name="sources" lazy>
        <section class="workbench-reading-section">
          <h3>书目来源</h3>
          <p v-if="paper.has_correction">此记录含管理员核对后的修订，原始来源与修改历史保留。</p>
          <a v-if="externalUrl(paper.source_record_id)" :href="externalUrl(paper.source_record_id)"
            target="_blank" rel="noopener noreferrer">查看元数据来源 ↗</a>
          <p v-else class="workbench-reading-muted">来源链接暂缺。</p>
        </section>
        <section v-if="enrichment.length" class="workbench-reading-section">
          <h3>补全进度</h3>
          <dl class="workbench-source-status">
            <div v-for="item in enrichment" :key="item.stage">
              <dt>{{ reading.stageLabel(item.stage) }}</dt>
              <dd>{{ reading.stateLabel(item.state) }}<template v-if="item.reason"> · {{ item.reason }}</template></dd>
            </div>
          </dl>
        </section>
        <section v-if="detail.crossref?.total != null" class="workbench-reading-section">
          <h3>Crossref原始条目</h3>
          <p class="workbench-reading-muted">显示 {{ detail.crossref.items.length }}/{{ detail.crossref.total }} 条。顺序沿用来源，可与参考文献列表交叉核对。</p>
          <ol v-if="detail.crossref.items.length" class="workbench-reference-list">
            <li v-for="item in detail.crossref.items" :key="item.ordinal">
              <div>
                <a v-if="externalUrl(item.doi)" :href="externalUrl(item.doi)" target="_blank" rel="noopener noreferrer">{{ item.title || item.description }} ↗</a>
                <strong v-else>{{ item.title || item.description }}</strong>
                <p v-if="item.title">{{ item.description }}</p>
              </div>
            </li>
          </ol>
          <p v-if="listError" class="workbench-drawer-error" role="alert">{{ listError }}</p>
          <ElButton v-if="detail.crossref.items.length < detail.crossref.total" :loading="paging === 'crossref'"
            :disabled="Boolean(paging)" @click="loadAll('crossref')">显示全部Crossref原始条目</ElButton>
        </section>
      </ElTabPane>
    </ElTabs>
  </article>
</template>
