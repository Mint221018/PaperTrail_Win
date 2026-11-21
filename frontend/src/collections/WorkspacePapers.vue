<script setup lang="ts">
import { computed } from 'vue'
import { ElButton } from 'element-plus'
import { externalUrl } from '../reading-links'
import type { WorkspaceContext, WorkspacePage, WorkspacePaper } from './types'

const props = defineProps<{ page: WorkspacePage; context: WorkspaceContext }>()
const emit = defineEmits<{ read: [paper: WorkspacePaper] }>()
const rows = computed(() => props.page.items.map(paper => ({
  paper,
  ...props.context.decorate(paper),
  title: paper.title?.trim() ? paper.title : '题名待补充',
  source: externalUrl(paper.source_record_id),
})))
const first = computed(() => props.page.offset + 1)
const last = computed(() => props.page.offset + props.page.items.length)
</script>

<template>
  <section class="workbench-surface collection-table-surface">
    <header class="collection-results-heading">
      <div>
        <strong>{{ page.total.toLocaleString('zh-CN') }} 篇论文</strong>
        <p class="workspace-muted">整理修订 #{{ page.collection.revision }}</p>
      </div>
      <div class="workspace-actions">
        <ElButton @click="context.actions.pending">查看待保存改动</ElButton>
        <ElButton type="primary" @click="context.actions.saveHistory">保存论文集历史</ElButton>
      </div>
    </header>
    <table v-if="rows.length" class="collection-table workspace-paper-table" aria-label="论文集论文">
      <thead><tr><th scope="col">论文</th><th scope="col">版本与备注</th><th scope="col">操作</th></tr></thead>
      <tbody>
        <tr v-for="{ paper, title, source, badges, version } in rows" :key="paper.paper_id">
          <td>
            <button class="collection-title-link" type="button" @click="emit('read', paper)">{{ title }}</button>
            <p>{{ paper.year || '年份暂缺' }} · {{ paper.venue || '发表场所待补充' }}</p>
            <div v-if="badges.length" class="workspace-paper-badges">
              <component :is="badge.href ? 'a' : 'span'" v-for="badge in badges" :key="badge.text"
                :class="['pill', badge.kind]" :title="badge.reason" :href="badge.href">{{ badge.text }}</component>
            </div>
            <p v-if="paper.abstract" class="workspace-excerpt">{{ paper.abstract }}</p>
            <details class="workspace-mobile-notes">
              <summary>版本与备注</summary>
              <p>{{ version }}</p>
              <p v-if="paper.entry_reason" class="workspace-note">{{ paper.entry_reason }}</p>
            </details>
            <div class="workspace-paper-links">
              <a class="collection-text-link" :href="'#graph?paper=' + encodeURIComponent(paper.paper_id)">引用关系</a>
              <ElButton text @click="context.actions.signals(paper)">标签依据</ElButton>
              <a v-if="source" class="collection-text-link" :href="source" target="_blank" rel="noopener noreferrer">来源 ↗</a>
            </div>
          </td>
          <td>
            <p>{{ version }}</p>
            <p v-if="paper.entry_reason" class="workspace-note">{{ paper.entry_reason }}</p>
          </td>
          <td class="workspace-entry-actions">
            <ElButton text @click="emit('read', paper)">查看详情</ElButton>
            <ElButton text @click="context.actions.editEntry(paper)">整理条目</ElButton>
            <ElButton text type="danger" class="workspace-danger" @click="context.actions.removeEntry(paper)">移出</ElButton>
          </td>
        </tr>
      </tbody>
    </table>
    <div v-else class="collection-empty">
      <p>{{ page.total ? '本页没有条目，请返回上一页。' : '还没有加入论文。' }}</p>
      <a v-if="!page.total" href="#search" class="collection-text-link">检索论文</a>
    </div>
    <nav v-if="page.total" class="collection-pagination" aria-label="论文分页">
      <span>{{ rows.length ? first + '–' + last + ' ／ ' : '共 ' }}{{ page.total.toLocaleString('zh-CN') }}</span>
      <ElButton v-if="page.offset" tag="a" :href="context.href('papers', Math.max(0, page.offset - page.limit))">上一页</ElButton>
      <ElButton v-else disabled>上一页</ElButton>
      <ElButton v-if="last < page.total" tag="a" :href="context.href('papers', page.offset + page.limit)">下一页</ElButton>
      <ElButton v-else disabled>下一页</ElButton>
    </nav>
  </section>
</template>
