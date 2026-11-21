<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElButton, ElOption, ElSelect } from 'element-plus'
import type { Collection, SystemContext, SystemPage } from './types'

const props = defineProps<{ context: SystemContext; page: SystemPage; selected: string[] | null }>()
const adopt = props.context.adopter()
const choices = ref<Collection[]>([])
const target = ref<number | 'new'>('new')
const name = ref((props.page.topic.label + '文献整理').slice(0, 100))
const loading = ref(false)
const saving = ref(false)
const ready = ref(false)
const error = ref('')
const count = computed(() => props.selected?.length ?? props.page.total)

async function load() {
  if (!props.context.signedIn) return
  loading.value = true
  ready.value = false
  error.value = ''
  try {
    choices.value = (await props.context.choices()).items
    ready.value = true
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : '暂时无法读取你的论文集。'
  } finally {
    loading.value = false
  }
}

async function submit() {
  if (!ready.value || saving.value) return
  saving.value = true
  error.value = ''
  try {
    await adopt(props.page, props.selected, choices.value.find(item => item.id === target.value), name.value.trim())
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : '加入论文集失败，请重试。'
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <div v-if="!context.signedIn" class="workbench-reading-section collection-drawer-content">
    <p>登录后可将论文加入你的论文集。</p>
    <a class="collection-text-link" href="#account">登录或注册</a>
  </div>
  <form v-else class="workbench-reading-section workbench-drawer-form" @submit.prevent="submit">
    <p>{{ context.window(page) }} · {{ count.toLocaleString('zh-CN') }} 篇</p>
    <p v-if="loading" role="status">正在读取你的论文集…</p>
    <label v-if="ready">目标论文集
      <ElSelect v-model="target" aria-label="目标论文集" :disabled="saving">
        <ElOption label="新建个人论文集" value="new" />
        <ElOption v-for="item in choices" :key="item.id" :value="item.id"
          :label="item.name + ' · ' + (item.active_branch_name || '主线')" />
      </ElSelect>
    </label>
    <label v-if="ready && target === 'new'">新论文集名称
      <input v-model="name" maxlength="100" required :disabled="saving">
    </label>
    <p v-if="error" class="workbench-drawer-error" role="alert">{{ error }}</p>
    <ElButton v-if="ready" type="primary" native-type="submit" :loading="saving">确认加入</ElButton>
    <ElButton v-else-if="!loading" @click="load">重试读取</ElButton>
  </form>
</template>
