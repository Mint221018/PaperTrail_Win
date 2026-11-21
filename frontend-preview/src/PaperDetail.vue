<script setup lang="ts">
import { ElButton } from 'element-plus'
import type { Paper } from './fixtures'

defineProps<{ paper: Paper; saved: boolean }>()
defineEmits<{ save: [paper: Paper] }>()
</script>

<template>
  <article class="detail">
    <p class="detail-topic">{{ paper.domain }}</p>
    <h2>{{ paper.title }}</h2>
    <p class="muted detail-authors">{{ paper.authors }}</p>
    <dl class="detail-metadata">
      <div><dt>发表</dt><dd>{{ paper.venue }} · {{ paper.year }}</dd></div>
      <div><dt>等级</dt><dd>{{ paper.tier }}</dd></div>
      <div><dt>被引次数</dt><dd>{{ paper.citations }}</dd></div>
    </dl>
    <h3>摘要</h3>
    <p class="detail-summary">{{ paper.summary }}</p>
    <ElButton type="primary" :disabled="saved" @click="$emit('save', paper)">
      {{ saved ? '已加入论文集' : '加入论文集' }}
    </ElButton>
  </article>
</template>
