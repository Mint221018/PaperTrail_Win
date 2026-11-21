<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElButton, ElOption, ElSelect } from 'element-plus'
import type { Filters, SearchContext } from './search-types'

const { context } = defineProps<{ context: SearchContext; inDrawer?: boolean }>()
const draft = defineModel<Filters>({ required: true })
defineEmits<{ apply: []; clear: [] }>()
const { filters, options, result } = context
const venue = ref<HTMLInputElement>()
const primary = [
  ['topic', '研究主题分类'], ['ccf', 'CCF等级'], ['year_from', '开始年份'], ['year_to', '结束年份'],
] as const
const advanced = [
  ['match', '关键词匹配'], ['field', '检索范围'], ['backend', '搜索引擎'],
] as const

onMounted(() => {
  if (venue.value) venue.value.after(context.attachSuggestions(venue.value, 'venue', 'workbench-venue-suggestions', () => draft.value.backend))
})
</script>

<template>
<aside class="workbench-filter-panel" aria-label="检索筛选">
  <div class="workbench-section-title">
    <h2 v-if="!inDrawer">筛选论文</h2>
    <ElButton link type="primary" @click="$emit('clear')">清空筛选</ElButton>
  </div>
  <div v-for="[key, label] in primary" :key="key" class="workbench-field">
    <span>{{ label }}</span>
    <ElSelect v-model="draft[key]" :aria-label="label" :placeholder="options[key][0][1]">
      <ElOption v-for="[value, text] in options[key]" :key="value" :value="value" :label="text" />
    </ElSelect>
  </div>
  <details class="workbench-more" :open="Boolean(filters.backend || filters.venue || draft.field !== 'all' || draft.match !== 'all')">
    <summary>更多筛选与搜索引擎</summary>
    <div v-for="[key, label] in advanced" :key="key" class="workbench-field">
      <span>{{ label }}</span>
      <ElSelect v-model="draft[key]" :aria-label="label" :placeholder="options[key][0][1]">
        <ElOption v-for="[value, text, disabled] in options[key]" :key="value" :value="value" :label="text" :disabled="disabled" />
      </ElSelect>
    </div>
    <label class="workbench-field">
      <span>发表场所</span>
      <input ref="venue" v-model="draft.venue" maxlength="200" form="workbench-query" aria-label="发表场所" placeholder="期刊或会议名称">
    </label>
  </details>
  <ElButton class="workbench-apply" type="primary" plain @click="$emit('apply')">应用筛选</ElButton>
  <details class="workbench-more">
    <summary>检索帮助与排序依据</summary>
    <p>年份范围含起止年，未指定年份表示不限。来源分类篇数覆盖本库已发布论文。</p>
    <p>{{ result.search_method || '词面检索。' }}</p>
    <p>被引次数为来源观测值，未知排在已观测的0次之后。</p>
  </details>
</aside>
</template>
