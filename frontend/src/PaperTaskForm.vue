<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElButton, ElCheckbox } from 'element-plus'
import type { PaperAction, ReadingContext, ReadingPaper } from './reading-types'

const props = defineProps<{ paper: ReadingPaper; action: PaperAction; reading: ReadingContext }>()
defineEmits<{ back: [] }>()
const titles = {
  outgoing: '补齐它引用的论文',
  incoming: '补齐引用它的论文',
  feedback: '反馈数据问题',
  enrich: '补全这篇论文',
}
const kinds = {
  metadata: '书目信息有误', identity: '论文身份或合并错误', version: '版本对应有误',
  reference: '参考文献有误', link: '原文链接有误', ccf: 'CCF匹配有误',
}
const fields = { '': '其他或暂不确定', title: '标题', authors: '作者', year: '年份', venue: '发表场所', abstract: '摘要' }
const incoming = computed(() => props.action === 'incoming')
const citation = computed(() => incoming.value || props.action === 'outgoing')
const currentYear = new Date().getFullYear()
const query = reactive({
  depth: 1, lookback: 5, year_from: props.paper.year || 2020, year_to: currentYear,
  max_nodes: 1000, max_edges: 10000, crossref: true,
})
const feedback = reactive({ kind: 'metadata', field: '', note: '', evidence: '' })
const selectedSources = ref(['arxiv', 'references', 'published'])
const busy = ref(false)
const error = ref('')
const completion = ref<{ message: string; href?: string; label?: string }>()

function toggleSource(id: string, checked: boolean) {
  selectedSources.value = checked ? [...selectedSources.value, id] : selectedSources.value.filter(source => source !== id)
}

async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const paper_id = props.paper.paper_id
    if (citation.value) {
      const { year_from, year_to, crossref, ...bounds } = query
      const result = await props.reading.cite({
        paper_id, direction: incoming.value ? 'incoming' : 'outgoing', ...bounds,
        ...(incoming.value ? { year_from, year_to } : {}), crossref: !incoming.value && crossref,
      })
      completion.value = {
        message: result.reused ? '已复用现有任务。' : '引用补全已排队，关闭页面后仍可继续。',
        href: '#citation-jobs?id=' + encodeURIComponent(result.job.id), label: '查看进度与结果',
      }
    } else if (props.action === 'feedback') {
      await props.reading.feedback({ paper_id, ...feedback })
      completion.value = { message: '已提交管理员审核。', href: '#account', label: '查看我的反馈' }
    } else {
      if (!selectedSources.value.length) throw Error('请至少选择一种补全来源。')
      await props.reading.enrich(paper_id, selectedSources.value)
      completion.value = { message: '补全任务已排队。', href: '#admin/history', label: '查看执行记录' }
    }
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : '操作失败，请重试。'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="workbench-reading-section workbench-task">
    <div class="workbench-task-heading">
      <h3>{{ titles[action] }}</h3>
      <ElButton link type="primary" @click="$emit('back')">返回论文详情</ElButton>
    </div>
    <div v-if="completion" role="status">
      <p>{{ completion.message }}</p>
      <a v-if="completion.href" :href="completion.href">{{ completion.label }}</a>
    </div>
    <div v-else-if="!reading.role">
      <p>请先登录，再提交这项操作。</p>
      <a href="#account">前往登录</a>
    </div>
    <form v-else class="workbench-drawer-form" @submit.prevent="submit">
      <template v-if="citation">
        <p class="workbench-reading-muted">
          {{ incoming ? '按发表年份追踪引用这篇论文的后续论文。' : '从这篇论文的参考文献向前追溯。第二层起继续查询被引论文的参考文献。' }}
          补全引用与必要书目，PDF由单独任务获取。
        </p>
        <div class="workbench-form-grid">
          <label>追溯层数<input v-model.number="query.depth" type="number" min="1" max="5" required></label>
          <label v-if="!incoming">向前追溯年数（0表示不限）<input v-model.number="query.lookback" type="number" min="0" max="100" required></label>
          <template v-else>
            <label>引用者开始年份<input v-model.number="query.year_from" type="number" min="1900" :max="currentYear" required></label>
            <label>引用者结束年份<input v-model.number="query.year_to" type="number" :min="query.year_from || 1900" :max="currentYear" required></label>
          </template>
        </div>
        <details>
          <summary>处理上限与来源补漏</summary>
          <div class="workbench-form-grid">
            <label>最多处理论文数<input v-model.number="query.max_nodes" type="number" min="1" max="10000" required></label>
            <label>最多处理引用关系<input v-model.number="query.max_edges" type="number" min="1" max="100000" required></label>
          </div>
          <ElCheckbox v-if="!incoming" v-model="query.crossref">OpenAlex缺项时用Crossref补漏</ElCheckbox>
        </details>
      </template>
      <template v-else-if="action === 'feedback'">
        <div class="workbench-form-grid">
          <label>问题类型<select v-model="feedback.kind"><option v-for="(text, value) in kinds" :key="value" :value="value">{{ text }}</option></select></label>
          <label>问题字段<select v-model="feedback.field"><option v-for="(text, value) in fields" :key="value" :value="value">{{ text }}</option></select></label>
        </div>
        <label>问题说明<textarea v-model="feedback.note" minlength="5" maxlength="1000" rows="4" required></textarea></label>
        <label>核对依据（可选）<input v-model="feedback.evidence" maxlength="1000" placeholder="来源链接或原文位置"></label>
      </template>
      <fieldset v-else>
        <legend>补全来源</legend>
        <p class="workbench-reading-muted">优先补缺项，复用已有资料。</p>
        <div v-for="source in reading.sources" :key="source.id">
          <ElCheckbox :model-value="selectedSources.includes(source.id)" @change="checked => toggleSource(source.id, checked === true)">{{ source.name }}</ElCheckbox>
          <p class="workbench-reading-muted">{{ source.description }}</p>
        </div>
      </fieldset>
      <p v-if="error" class="workbench-drawer-error" role="alert">{{ error }}</p>
      <ElButton type="primary" native-type="submit" :loading="busy">
        {{ citation ? '开始补齐引用' : action === 'feedback' ? '提交管理员审核' : '开始补全这篇论文' }}
      </ElButton>
    </form>
  </section>
</template>
