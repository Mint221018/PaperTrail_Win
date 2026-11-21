<script setup lang="ts">
import { ElButton, ElOption, ElSelect } from 'element-plus'
import { domains, tiers, type Filters } from './fixtures'

const filters = defineModel<Filters>({ required: true })
defineEmits<{ reset: [] }>()
</script>

<template>
  <div class="filter-fields">
    <label class="filter-field">
      <span>研究方向</span>
      <ElSelect v-model="filters.domain" aria-label="研究方向" placeholder="全部方向">
        <ElOption label="全部方向" value="" />
        <ElOption v-for="domain in domains" :key="domain" :label="domain" :value="domain" />
      </ElSelect>
    </label>
    <label class="filter-field">
      <span>发表年份</span>
      <ElSelect v-model="filters.year" aria-label="发表年份" placeholder="不限年份">
        <ElOption label="不限年份" value="" />
        <ElOption v-for="year in [2026, 2025, 2024]" :key="year" :label="String(year)" :value="year" />
      </ElSelect>
    </label>
    <label class="filter-field">
      <span>CCF等级</span>
      <ElSelect v-model="filters.tier" aria-label="CCF等级" placeholder="全部等级">
        <ElOption label="全部等级" value="" />
        <ElOption v-for="tier in tiers" :key="tier" :label="tier" :value="tier" />
      </ElSelect>
    </label>
    <ElButton text class="reset-filters" @click="$emit('reset')">清空筛选</ElButton>
  </div>
</template>
