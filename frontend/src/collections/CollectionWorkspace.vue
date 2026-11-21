<script setup lang="ts">
import { onMounted, ref, shallowRef } from 'vue'
import { ElButton, ElConfigProvider, ElDrawer, ElDropdown, ElDropdownItem, ElDropdownMenu } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import PaperReading from '../PaperReading.vue'
import WorkspacePapers from './WorkspacePapers.vue'
import type { WorkspaceContext, WorkspacePaper, WorkspaceTab } from './types'

const { context } = defineProps<{ context: WorkspaceContext }>()
const { actions, collection, panel, tab } = context
const tabs: { key: WorkspaceTab; label: string }[] = [
  { key: 'papers', label: '论文列表' },
  { key: 'graph', label: '研究脉络' },
  { key: 'history', label: '历史记录' },
]
const more = [
  { label: '导出研究资料', execute: actions.export },
  { label: '补齐本集合引用资料', execute: actions.references },
  { label: '删除论文集', execute: actions.delete, danger: true },
]
const content = ref<HTMLElement>()
const drawer = ref(false)
const paper = shallowRef<WorkspacePaper>()

onMounted(() => {
  // 历史图和引用图保留原来的渲染器、事件监听及路由释放流程。
  if (panel) content.value?.append(panel)
})

function read(item: WorkspacePaper) {
  paper.value = item
  drawer.value = true
}
</script>

<template>
  <ElConfigProvider :locale="zhCn">
    <section class="collection-workbench personal-workspace">
      <a class="collection-text-link collection-back" href="#collections">← 返回我的论文集</a>
      <header class="collection-workbench-heading workspace-header">
        <div class="workspace-heading-title">
          <h1>{{ collection.name }}</h1>
          <p>{{ collection.paper_count.toLocaleString('zh-CN') }} 篇 · 当前分支 <strong>{{ collection.active_branch_name || '主线' }}</strong></p>
        </div>
        <div class="workspace-actions">
          <ElButton @click="actions.branches">管理研究分支</ElButton>
          <ElButton @click="actions.merge">合并其他分支</ElButton>
          <ElButton type="primary" tag="a" href="#search">继续检索论文</ElButton>
          <ElDropdown trigger="click" placement="bottom-end">
            <ElButton aria-label="更多论文集操作">更多操作 <span class="workspace-more-arrow" aria-hidden="true">▾</span></ElButton>
            <template #dropdown>
              <ElDropdownMenu>
                <ElDropdownItem v-for="action in more" :key="action.label" :divided="action.danger"
                  :class="{ 'workspace-danger': action.danger }" @click="action.execute">{{ action.label }}</ElDropdownItem>
              </ElDropdownMenu>
            </template>
          </ElDropdown>
        </div>
      </header>
      <section class="workbench-surface collection-topic workspace-profile">
        <div class="collection-workbench-heading">
          <h2>论文集简介</h2>
          <ElButton text type="primary" @click="actions.editProfile">编辑简介与研究信息</ElButton>
        </div>
        <p v-if="collection.description" class="collection-summary">{{ collection.description }}</p>
        <p v-else class="workspace-muted">当前分支还没有简介。</p>
        <dl v-if="collection.question || collection.scope" class="workspace-profile-fields">
          <div v-if="collection.question"><dt>研究问题</dt><dd>{{ collection.question }}</dd></div>
          <div v-if="collection.scope"><dt>范围</dt><dd>{{ collection.scope }}</dd></div>
        </dl>
      </section>
      <nav class="workspace-tabs" aria-label="论文集内容">
        <a v-for="item in tabs" :key="item.key" :href="context.href(item.key)"
          :aria-current="tab === item.key ? 'page' : undefined">{{ item.label }}</a>
      </nav>
      <WorkspacePapers v-if="context.papers" :context="context" :page="context.papers" @read="read" />
      <div v-else ref="content" class="workspace-panel-content"></div>
    </section>
    <ElDrawer v-model="drawer" direction="rtl" title="论文详情" size="min(100%, 680px)" append-to-body destroy-on-close
      modal-class="workbench-drawer-overlay" class="workbench-drawer">
      <PaperReading v-if="paper" :key="paper.paper_id" :paper="paper" :reading="context.reading" />
    </ElDrawer>
  </ElConfigProvider>
</template>
