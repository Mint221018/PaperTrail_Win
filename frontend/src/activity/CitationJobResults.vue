<script setup lang="ts">
import { ElButton } from 'element-plus'
import { number, stateTone } from './activity-state'
import type { JobDetail, JobItem } from './types'

const { detail, itemState } = defineProps<{ detail: JobDetail; itemState: (state: string) => string }>()

function jobUrl(offset: number) {
  return '#citation-jobs?' + new URLSearchParams({ id: detail.job.id, offset: String(offset) })
}
function paperUrl(item: JobItem) {
  if (item.paper_id) return '#graph?' + new URLSearchParams({ paper: item.paper_id })
  if (item.source_id.startsWith('https://')) return '#graph?' + new URLSearchParams({ source: item.source_id })
}
function layer(item: JobItem) {
  if (!item.depth) return '起点论文'
  return '第 ' + item.depth + ' 层' + (detail.job.params.direction === 'incoming' ? '引用者' : '参考文献')
}
const phaseLabels: Record<string, string> = { incoming: '查找引用者', relations: '引用关系', metadata: '必要书目' }
</script>

<template>
  <section class="workbench-surface collection-table-surface">
    <header class="collection-results-heading">
      <h2>逐项结果</h2>
      <span>共 {{ number(detail.job.total) }} 项</span>
    </header>
    <table v-if="detail.items.length" class="collection-table activity-table activity-result-table" aria-label="引用补全逐项结果">
      <thead><tr><th scope="col">论文</th><th scope="col">状态</th><th scope="col">处理依据</th><th scope="col">操作</th></tr></thead>
      <tbody>
        <tr v-for="item in detail.items" :key="item.source_id + ':' + item.phase">
          <td><strong>{{ item.title }}</strong><p>{{ layer(item) }} · {{ phaseLabels[item.phase] || '必要书目' }}</p>
            <p v-if="item.reason" class="activity-mobile-meta">{{ item.reason }}</p></td>
          <td><span class="activity-state" :class="stateTone(item.state)">{{ itemState(item.state) }}</span></td>
          <td class="activity-result-reason">{{ item.reason || '—' }}</td>
          <td><a v-if="paperUrl(item)" class="collection-text-link" :href="paperUrl(item)">查看引用图</a></td>
        </tr>
      </tbody>
    </table>
    <p v-else class="collection-empty">{{ detail.offset ? '本页没有结果，请返回上一页。' : '暂无逐项结果。' }}</p>
    <nav v-if="detail.job.total || detail.offset" class="collection-pagination" aria-label="逐项结果分页">
      <span v-if="detail.items.length">{{ number(detail.offset + 1) }}–{{ number(detail.offset + detail.items.length) }} ／ {{ number(detail.job.total) }}</span>
      <ElButton v-if="detail.offset" tag="a" :href="jobUrl(Math.max(0, detail.offset - detail.limit))">上一页</ElButton>
      <ElButton v-else disabled>上一页</ElButton>
      <ElButton v-if="detail.offset + detail.items.length < detail.job.total" tag="a" :href="jobUrl(detail.offset + detail.limit)">下一页</ElButton>
      <ElButton v-else disabled>下一页</ElButton>
    </nav>
  </section>
</template>
