<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElButton, ElConfigProvider, ElDrawer } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { externalUrl } from '../reading-links'
import { activityTime, stateTone } from './activity-state'
import type { Admission, AdmissionContext } from './types'
import { useActivityPolling } from './useActivityPolling'

const { context } = defineProps<{ context: AdmissionContext }>()
const completed = new Set(['complete', 'rejected', 'cancelled'])
const reviewLabels: Record<string, string> = { approve: '批准', reject: '驳回', pause: '暂停', retry: '重试', cancel: '停止' }
const { data, loading, error, refresh } = useActivityPolling(context.load,
  result => result.items.some(item => !completed.has(item.state)), 4000, context.signedIn)
const items = computed(() => data.value?.items ?? [])
const selectedId = ref('')
const open = ref(false)
const selection = computed(() => items.value.find(item => item.id === selectedId.value))
const source = computed(() => externalUrl(selection.value?.source_id))

function show(item: Admission) {
  selectedId.value = item.id
  open.value = true
}
</script>

<template>
  <ElConfigProvider :locale="zhCn">
    <section class="collection-workbench activity-workbench">
      <header class="collection-workbench-heading">
        <div>
          <h1>{{ context.isAdmin ? '论文收录申请' : '我的收录申请' }}</h1>
          <p v-if="data">最近 {{ items.length }} 条申请</p>
        </div>
        <div v-if="context.signedIn" class="activity-actions">
          <a v-if="context.isAdmin" href="#admin/admissions" class="collection-text-link">进入收录审核</a>
          <ElButton :loading="loading" @click="refresh()">刷新</ElButton>
        </div>
      </header>
      <section v-if="!context.signedIn" class="workbench-surface collection-empty">
        <h2>登录后查看收录申请</h2>
        <a href="#account" class="collection-text-link">登录或注册</a>
      </section>
      <p v-if="loading && !data" class="workbench-surface collection-status" role="status">正在读取收录申请…</p>
      <p v-if="error" class="workbench-surface collection-status activity-error" role="alert">{{ error }}</p>
      <div v-if="data" class="workbench-surface collection-table-surface">
        <table v-if="items.length" class="collection-table activity-table" aria-label="论文收录申请">
          <thead><tr><th scope="col">申请论文</th><th scope="col">状态</th><th scope="col">最近更新</th><th scope="col">操作</th></tr></thead>
          <tbody>
            <tr v-for="item in items" :key="item.id">
              <td>
                <button class="collection-title-link" type="button" @click="show(item)">{{ item.title }}</button>
                <p v-if="item.message || item.decision" class="activity-excerpt">{{ item.message || item.decision }}</p>
                <p class="activity-mobile-meta">{{ activityTime(item.updated) }}</p>
              </td>
              <td><span class="activity-state" :class="stateTone(item.state)">{{ context.stateLabel(item.state) }}</span></td>
              <td>{{ activityTime(item.updated) }}</td>
              <td><ElButton text @click="show(item)">查看详情</ElButton></td>
            </tr>
          </tbody>
        </table>
        <p v-else class="collection-empty">暂无申请。可从引用图的库外论文节点发起收录申请。</p>
      </div>
    </section>
    <ElDrawer v-model="open" title="收录申请详情" direction="rtl" size="min(100%, 560px)" append-to-body destroy-on-close
      modal-class="workbench-drawer-overlay" class="workbench-drawer">
      <template v-if="selection">
        <section class="workbench-reading-section activity-admission-summary">
          <h2>{{ selection.title }}</h2>
          <p><span class="activity-state" :class="stateTone(selection.state)">{{ context.stateLabel(selection.state) }}</span></p>
          <p v-if="selection.message && selection.message !== selection.decision">{{ selection.message }}</p>
          <p v-if="selection.decision">审核意见：{{ selection.decision }}</p>
          <p v-if="selection.next_run && selection.next_run > Date.now() / 1000">预计下次尝试：{{ activityTime(selection.next_run) }}</p>
          <p v-if="selection.note">我的说明：{{ selection.note }}</p>
          <p v-for="applicant in selection.applicants" :key="applicant.username">{{ applicant.username }}：{{ applicant.note || '未填写说明' }}</p>
          <div class="activity-actions">
            <a v-if="source" :href="source" target="_blank" rel="noopener noreferrer">查看来源 ↗</a>
            <a v-if="selection.paper_id" :href="'#graph?paper=' + encodeURIComponent(selection.paper_id)">打开主库论文与引用图</a>
          </div>
        </section>
        <section class="workbench-reading-section activity-admission-summary">
          <h3>审核历史</h3>
          <ol v-if="selection.history.length" class="activity-audit">
            <li v-for="(record, index) in selection.history" :key="index">
              <strong>{{ reviewLabels[record.action] || record.action }}</strong>
              <span>{{ activityTime(record.created) }}</span>
              <p v-if="record.reason">{{ record.reason }}</p>
            </li>
          </ol>
          <p v-else class="activity-muted">暂无审核记录。</p>
        </section>
      </template>
      <p v-else class="workbench-reading-section">此申请已移出最近的申请列表。</p>
    </ElDrawer>
  </ElConfigProvider>
</template>
