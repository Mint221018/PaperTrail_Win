<script setup lang="ts">
import { reactive, ref } from 'vue'
import { ElButton } from 'element-plus'
import type { CollectionDraft } from './reading-types'

const props = defineProps<{ create: (draft: CollectionDraft) => Promise<void> }>()
const draft = reactive({ name: '', description: '', question: '', scope: '' })
const saving = ref(false)
const error = ref('')

async function submit() {
  if (saving.value) return
  saving.value = true
  error.value = ''
  try {
    await props.create({ ...draft })
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : '创建失败，请重试。'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <form class="workbench-reading-section workbench-drawer-form" @submit.prevent="submit">
    <label>论文集名称<input v-model="draft.name" maxlength="100" required></label>
    <label>论文集简介（可选）<textarea v-model="draft.description" maxlength="1000" rows="3"></textarea></label>
    <label>研究问题<textarea v-model="draft.question" rows="3"></textarea></label>
    <label>范围条件<input v-model="draft.scope" maxlength="2000"></label>
    <p v-if="error" class="workbench-drawer-error" role="alert">{{ error }}</p>
    <ElButton type="primary" native-type="submit" :loading="saving">创建并进入论文集</ElButton>
  </form>
</template>
