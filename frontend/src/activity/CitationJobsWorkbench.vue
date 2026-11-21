<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElButton, ElConfigProvider, ElDrawer } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { activityTime, messageOf, number, stateTone } from './activity-state'
import CitationJobResults from './CitationJobResults.vue'
import type { CitationContext, Job, JobControl, JobDetail, JobLimits } from './types'
import { useActivityPolling } from './useActivityPolling'

const { context } = defineProps<{ context: CitationContext }>()
const active = new Set(['queued', 'working', 'waiting_quota', 'waiting_source', 'archiving'])
const { data, error, loading, refresh } = useActivityPolling<JobDetail | { items: Job[] }>(
  () => context.selected ? context.detail() : context.load(),
  result => ('job' in result ? [result.job] : result.items).some(job => active.has(job.state)),
  2500, context.signedIn,
)
const detail = computed(() => data.value && 'job' in data.value ? data.value : undefined)
const jobs = computed(() => data.value && !('job' in data.value) ? data.value.items : [])
const pending = reactive(new Set<string>())
const actionError = ref('')
const limitJob = ref<Job>()
const limitDrawer = ref(false)
const limitError = ref('')
const limits = reactive<JobLimits>({ max_nodes: 0, max_edges: 0 })
const nodeMaximum = 10000
const edgeMaximum = 100000
const labels: Record<JobControl, string> = {
  pause: '暂停', resume: '继续未完成项', retry: '重试失败与缺项', limits: '提高上限并继续', cancel: '取消任务',
}
const canRaise = computed(() => limitJob.value &&
  (limitJob.value.params.max_nodes < nodeMaximum || limitJob.value.params.max_edges < edgeMaximum))

function detailUrl(job: Job) {
  return '#citation-jobs?' + new URLSearchParams({ id: job.id })
}
function range(job: Job) {
  const p = job.params
  if (p.direction === 'incoming') return p.year_from + '–' + p.year_to + ' 年 · 最多 ' + p.depth + ' 层'
  const years = p.lookback ? '向前 ' + p.lookback + ' 年' : '全部年份'
  return years + ' · 最多 ' + p.depth + ' 层'
}
function openLimits(job: Job) {
  limitJob.value = job
  limits.max_nodes = Math.min(job.params.max_nodes * 2, nodeMaximum)
  limits.max_edges = Math.min(job.params.max_edges * 2, edgeMaximum)
  limitError.value = ''
  limitDrawer.value = true
}

async function perform(job: Job, action: JobControl, raised?: JobLimits) {
  if (pending.has(job.id)) return
  if (action === 'limits') {
    openLimits(job)
    return
  }
  pending.add(job.id)
  actionError.value = ''
  limitError.value = ''
  try {
    await context.change(job.id, action, raised)
    if (raised) limitDrawer.value = false
    await refresh('after-change')
  } catch (problem) {
    if (raised) limitError.value = messageOf(problem)
    else actionError.value = messageOf(problem)
  } finally {
    pending.delete(job.id)
  }
}

function resumeWithLimits() {
  const job = limitJob.value
  if (!job || !canRaise.value) return
  if (limits.max_nodes === job.params.max_nodes && limits.max_edges === job.params.max_edges) {
    limitError.value = '请至少提高一项处理上限。'
    return
  }
  void perform(job, 'resume', { ...limits })
}
</script>

<template>
  <ElConfigProvider :locale="zhCn">
    <section class="collection-workbench activity-workbench">
      <a v-if="context.selected" href="#citation-jobs" class="collection-text-link collection-back">← 返回任务列表</a>
      <header class="collection-workbench-heading">
        <div>
          <h1>{{ detail?.job.label || '引用补全任务' }}</h1>
          <p v-if="detail">发起者 {{ detail.job.owner }} · 更新于 {{ activityTime(detail.job.updated) }}</p>
          <p v-else-if="data">最近 {{ jobs.length }} 项任务</p>
        </div>
        <ElButton v-if="context.signedIn" :loading="loading" @click="refresh()">刷新</ElButton>
      </header>
      <section v-if="!context.signedIn" class="workbench-surface collection-empty">
        <h2>登录后查看引用补全任务</h2>
        <a href="#account" class="collection-text-link">登录或注册</a>
      </section>
      <p v-if="loading && !data" class="workbench-surface collection-status" role="status">正在读取引用补全任务…</p>
      <p v-if="error || actionError" class="workbench-surface collection-status activity-error" role="alert">{{ actionError || error }}</p>

      <template v-if="detail">
        <section class="workbench-surface collection-topic activity-job-detail">
          <div class="collection-workbench-heading">
            <span class="activity-state" :class="stateTone(detail.job.state)">{{ context.stateLabel(detail.job.state) }}</span>
            <div class="activity-actions">
              <ElButton v-for="control in context.controls(detail.job.state)" :key="control"
                :type="control === 'cancel' ? 'danger' : undefined" :plain="control === 'cancel'"
                :disabled="pending.has(detail.job.id)" @click="perform(detail.job, control)">{{ labels[control] }}</ElButton>
            </div>
          </div>
          <p>{{ range(detail.job) }}</p>
          <p v-if="detail.job.message" class="activity-muted">{{ detail.job.message }}</p>
          <p v-if="detail.job.next_run && detail.job.next_run > Date.now() / 1000">预计下次尝试：{{ activityTime(detail.job.next_run) }}</p>
          <dl class="activity-metrics">
            <div><dt>起点论文</dt><dd>{{ number(detail.job.roots) }}</dd></div>
            <div><dt>已开始处理的节点</dt><dd>{{ number(detail.job.visited) }}</dd><small>上限 {{ number(detail.job.params.max_nodes) }}</small></div>
            <div><dt>已处理关系</dt><dd>{{ number(detail.job.seen_edges) }}</dd><small>上限 {{ number(detail.job.params.max_edges) }}</small></div>
            <div><dt>新增来源关系</dt><dd>{{ number(detail.job.new_edges) }}</dd></div>
          </dl>
          <p v-if="detail.job.result?.verified" class="activity-muted">HDFS归档与Spark读回核验完成 · {{ number(detail.job.result.canonical_edges ?? 0) }} 条去重引用关系</p>
          <a v-if="detail.job.collection_id" :href="'#collection/' + detail.job.collection_id + '?tab=graph'" class="collection-text-link collection-back">查看集合引用图</a>
        </section>
        <CitationJobResults :detail="detail" :item-state="context.itemState" />
      </template>

      <div v-else-if="data" class="workbench-surface collection-table-surface">
        <table v-if="jobs.length" class="collection-table activity-table activity-job-table" aria-label="引用补全任务">
          <thead><tr><th scope="col">任务与范围</th><th scope="col">状态</th><th scope="col">处理进度</th><th scope="col">操作</th></tr></thead>
          <tbody>
            <tr v-for="job in jobs" :key="job.id">
              <td>
                <a class="collection-title-link" :href="detailUrl(job)">{{ job.label }}</a>
                <p>{{ range(job) }}</p>
                <p v-if="job.message" class="activity-excerpt">{{ job.message }}</p>
                <p class="activity-mobile-meta">已开始 {{ number(job.visited) }} 个节点 · 已处理 {{ number(job.seen_edges) }} 条关系</p>
              </td>
              <td><span class="activity-state" :class="stateTone(job.state)">{{ context.stateLabel(job.state) }}</span></td>
              <td>已开始 {{ number(job.visited) }} 个节点<p>已处理 {{ number(job.seen_edges) }} 条关系</p></td>
              <td>
                <a class="collection-text-link" :href="detailUrl(job)">查看逐项结果</a>
                <ElButton v-if="context.controls(job.state).includes('pause')" text
                  :disabled="pending.has(job.id)" @click="perform(job, 'pause')">暂停</ElButton>
                <ElButton v-else-if="context.controls(job.state).includes('resume')" text
                  :disabled="pending.has(job.id)" @click="perform(job, 'resume')">继续</ElButton>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-else class="collection-empty">尚无任务。可从论文详情或论文集发起引用补全。</p>
      </div>
    </section>

    <ElDrawer v-model="limitDrawer" title="提高上限并继续" direction="rtl" size="min(100%, 480px)"
      append-to-body destroy-on-close modal-class="workbench-drawer-overlay" class="workbench-drawer">
      <form v-if="limitJob" class="workbench-reading-section workbench-drawer-form" @submit.prevent="resumeWithLimits">
        <p>{{ limitJob.label }}</p>
        <p v-if="!canRaise">已达到系统允许的最大处理规模。可从单篇论文或较小的论文集创建新任务。</p>
        <template v-else>
          <label>论文节点上限
            <input v-model.number="limits.max_nodes" :min="limitJob.params.max_nodes" :max="nodeMaximum" type="number" required>
          </label>
          <label>引用关系上限
            <input v-model.number="limits.max_edges" :min="limitJob.params.max_edges" :max="edgeMaximum" type="number" required>
          </label>
          <p>继续处理尚未完成的项目。</p>
          <p v-if="limitError" class="workbench-drawer-error" role="alert">{{ limitError }}</p>
          <ElButton type="primary" native-type="submit" :loading="pending.has(limitJob.id)">保存上限并继续</ElButton>
        </template>
      </form>
    </ElDrawer>
  </ElConfigProvider>
</template>
