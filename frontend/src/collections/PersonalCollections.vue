<script setup lang="ts">
import { ref, shallowRef } from 'vue'
import { ElButton, ElConfigProvider, ElDrawer, ElEmpty } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import CollectionCreateForm from '../CollectionCreateForm.vue'
import type { Collection, Deletion, PersonalContext } from './types'

const { context } = defineProps<{ context: PersonalContext }>()
const items = ref([...context.items])
const creating = ref(false)
const deleting = ref(false)
const target = shallowRef<Collection>()
const preview = shallowRef<Deletion>()
const checking = ref(false)
const removing = ref(false)
const error = ref('')
let previewRequest = 0

async function checkDeletion(collection: Collection) {
  const request = ++previewRequest
  target.value = collection
  preview.value = undefined
  error.value = ''
  deleting.value = true
  checking.value = true
  try {
    const result = await context.previewDeletion(collection.id)
    if (request === previewRequest) preview.value = result
  } catch (problem) {
    if (request === previewRequest) error.value = problem instanceof Error ? problem.message : '无法读取删除范围。'
  } finally {
    if (request === previewRequest) checking.value = false
  }
}

function cancelDeletion(done: () => void) {
  if (removing.value) return
  previewRequest++
  done()
}

async function remove() {
  if (!preview.value || removing.value) return
  const current = preview.value
  removing.value = true
  error.value = ''
  try {
    await context.remove(current)
    items.value = items.value.filter(item => item.id !== current.id)
    deleting.value = false
  } catch (problem) {
    if ((problem as { status?: number })?.status === 409) preview.value = undefined
    error.value = problem instanceof Error ? problem.message : '删除失败，请重试。'
  } finally {
    removing.value = false
  }
}
</script>

<template>
  <ElConfigProvider :locale="zhCn">
    <section class="collection-workbench">
      <header class="collection-workbench-heading">
        <div><h1>我的论文集</h1><p v-if="context.allowed">{{ items.length }} 个论文集</p></div>
        <ElButton v-if="context.allowed" type="primary" @click="creating = true">新建论文集</ElButton>
      </header>
      <section v-if="!context.allowed" class="workbench-surface collection-empty">
        <h2>登录后查看我的论文集</h2>
        <p>在账户里保存论文集、分支和历史记录。</p>
        <a class="collection-text-link" href="#account">登录或注册</a>
      </section>
      <ElEmpty v-else-if="!items.length" class="workbench-surface"
        description="还没有论文集。可从检索结果或引用图加入论文。"><template #image><span /></template></ElEmpty>
      <div v-else class="workbench-surface collection-table-surface">
        <table class="collection-table personal-collection-table" aria-label="我的论文集">
          <thead><tr><th scope="col">论文集</th><th scope="col">当前分支</th><th scope="col">论文数</th><th scope="col">操作</th></tr></thead>
          <tbody>
            <tr v-for="item in items" :key="item.id">
              <td>
                <a class="collection-title-link" :href="'#collection/' + item.id">{{ item.name }}</a>
                <p v-if="item.description || item.question">{{ item.description || item.question }}</p>
                <p v-if="item.scope">{{ item.scope }}</p>
                <p class="collection-mobile-meta">{{ item.active_branch_name || '主线' }} · {{ item.paper_count }} 篇</p>
              </td>
              <td>{{ item.active_branch_name || '主线' }}</td>
              <td>{{ item.paper_count }}</td>
              <td>
                <a class="collection-text-link" :href="'#collection/' + item.id">进入论文集</a>
                <ElButton class="collection-delete" text type="danger"
                  :aria-label="'删除 ' + item.name" @click="checkDeletion(item)">删除</ElButton>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <ElDrawer v-if="context.allowed" v-model="creating" class="workbench-drawer" modal-class="workbench-drawer-overlay" title="新建论文集"
        size="min(480px, 100vw)" append-to-body destroy-on-close>
        <CollectionCreateForm :create="context.create" />
      </ElDrawer>
      <ElDrawer v-model="deleting" class="workbench-drawer" modal-class="workbench-drawer-overlay" title="删除论文集"
        size="min(480px, 100vw)" append-to-body :before-close="cancelDeletion">
        <div class="workbench-reading-section collection-drawer-content">
          <h3>{{ target?.name }}</h3>
          <p v-if="checking" role="status">正在核对删除范围…</p>
          <template v-if="preview">
            <p>将永久删除此论文集的全部分支、备注、版本选择和保存历史。主库中的论文会保留。</p>
            <dl class="collection-deletion-totals">
              <div><dt>当前分支论文</dt><dd>{{ preview.paper_count }} 篇</dd></div>
              <div><dt>分支</dt><dd>{{ preview.branch_count }} 个</dd></div>
              <div><dt>历史</dt><dd>{{ preview.history_count }} 条</dd></div>
            </dl>
          </template>
          <p v-if="error" class="workbench-drawer-error" role="alert">{{ error }}</p>
          <div class="collection-drawer-actions">
            <ElButton :disabled="removing" @click="cancelDeletion(() => { deleting = false })">取消</ElButton>
            <ElButton v-if="preview" type="danger" :loading="removing" @click="remove">确认删除</ElButton>
            <ElButton v-else-if="!checking && target" @click="checkDeletion(target)">重新核对</ElButton>
          </div>
        </div>
      </ElDrawer>
    </section>
  </ElConfigProvider>
</template>
