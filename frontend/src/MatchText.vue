<script setup lang="ts">
import { computed } from 'vue'
import type { Fragment } from './search-types'

const props = defineProps<{ fragments?: Fragment[]; fallback?: string }>()
const usable = computed(() => props.fragments?.some(fragment => fragment.text?.trim()))
</script>

<template>
  <template v-if="usable">
    <template v-for="(fragment, index) in fragments" :key="index"><mark v-if="fragment.match">{{ fragment.text }}</mark><template v-else>{{ fragment.text }}</template></template>
  </template>
  <template v-else>{{ fallback }}</template>
</template>
