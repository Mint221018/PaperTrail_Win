<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElButton } from 'element-plus'
import { messageOf } from '../activity/activity-state'

type Feedback = { id: number; title: string; note: string; state: string; decision?: string }
type AccountContext = {
  user: { username: string; role: string } | null
  signIn: (username: string, password: string, registration: boolean) => Promise<void>
  signOut: () => Promise<void>
  feedback: () => Promise<{ items: Feedback[] }>
  sourceSettings: () => Promise<HTMLElement>
}

const { context } = defineProps<{ context: AccountContext }>()
const registration = ref(false)
const username = ref('')
const password = ref('')
const session = reactive({ busy: false, error: '' })
const sourceHost = ref<HTMLElement>()
const source = reactive({ busy: false, error: '' })
const feedback = reactive({ busy: false, error: '', items: [] as Feedback[] })
const states: Record<string, { label: string; tone: string }> = {
  pending: { label: '待审核', tone: 'waiting' },
  verify: { label: '待核实', tone: 'waiting' },
  correct: { label: '已修正', tone: 'success' },
  reject: { label: '已驳回', tone: 'quiet' },
}

async function changeSession() {
  if (session.busy) return
  session.busy = true
  session.error = ''
  try {
    if (context.user) await context.signOut()
    else {
      await context.signIn(username.value, password.value, registration.value)
      password.value = ''
    }
  } catch (problem) {
    session.error = messageOf(problem)
  } finally {
    session.busy = false
  }
}

function toggleRegistration() {
  registration.value = !registration.value
  session.error = ''
}

async function loadSettings() {
  source.busy = true
  source.error = ''
  try {
    const settings = await context.sourceSettings()
    sourceHost.value?.replaceChildren(settings)
  } catch (problem) {
    source.error = messageOf(problem)
  } finally {
    source.busy = false
  }
}

async function loadFeedback() {
  feedback.busy = true
  feedback.error = ''
  try {
    feedback.items = (await context.feedback()).items
  } catch (problem) {
    feedback.error = messageOf(problem)
  } finally {
    feedback.busy = false
  }
}

onMounted(() => {
  if (context.user) {
    void loadSettings()
    void loadFeedback()
  }
})
</script>

<template>
  <section class="collection-workbench account-workbench">
    <form v-if="!context.user" class="workbench-surface account-sign-in workbench-drawer-form" @submit.prevent="changeSession">
      <header>
        <h1>{{ registration ? '注册研究用户' : '登录研究空间' }}</h1>
        <p class="account-muted">登录后可管理论文集、跟踪引用补全和查看反馈。</p>
      </header>
      <label>用户名<input v-model="username" name="username" autocomplete="username" minlength="2" maxlength="40" required></label>
      <label>密码<input v-model="password" name="password" type="password"
        :autocomplete="registration ? 'new-password' : 'current-password'" minlength="10" maxlength="128" required></label>
      <p v-if="session.error" class="workbench-drawer-error" role="alert">{{ session.error }}</p>
      <div class="account-actions">
        <ElButton type="primary" native-type="submit" :loading="session.busy">{{ registration ? '注册' : '登录' }}</ElButton>
        <ElButton :disabled="session.busy" @click="toggleRegistration">{{ registration ? '已有账户，返回登录' : '注册普通用户' }}</ElButton>
      </div>
      <details v-if="!registration" class="account-help">
        <summary>首次登录管理员账户</summary>
        <p class="account-muted">启动时生成的管理员登录信息位于数据库旁的-admin.txt文件。</p>
      </details>
    </form>
    <template v-else>
      <header class="collection-workbench-heading">
        <div>
          <h1>我的账户与反馈</h1>
          <p>{{ context.user.username }} · {{ context.user.role === 'admin' ? '管理员' : '研究用户' }}</p>
        </div>
        <div class="account-actions">
          <a v-if="context.user.role === 'admin'" class="collection-text-link" href="#admin">打开管理概览</a>
          <ElButton :loading="session.busy" @click="changeSession">退出登录</ElButton>
        </div>
      </header>
      <p v-if="session.error" class="workbench-drawer-error" role="alert">{{ session.error }}</p>
      <div class="account-panels">
        <section class="workbench-surface account-panel" aria-labelledby="account-sources" :aria-busy="source.busy">
          <h2 id="account-sources">OpenAlex数据源设置</h2>
          <p v-if="source.busy" class="account-muted" role="status">正在读取设置…</p>
          <div v-else-if="source.error" class="account-actions">
            <p class="workbench-drawer-error" role="alert">{{ source.error }}</p>
            <ElButton @click="loadSettings">重试</ElButton>
          </div>
          <div ref="sourceHost"></div>
        </section>
        <section class="workbench-surface account-panel account-feedback" aria-labelledby="account-feedback" :aria-busy="feedback.busy">
          <header class="collection-results-heading">
            <h2 id="account-feedback">我提交的数据问题</h2>
            <span v-if="feedback.items.length">{{ feedback.items.length }} 条</span>
          </header>
          <p v-if="feedback.busy" class="account-feedback-message account-muted" role="status">正在读取反馈…</p>
          <div v-else-if="feedback.error" class="account-feedback-message account-actions">
            <p class="workbench-drawer-error" role="alert">{{ feedback.error }}</p>
            <ElButton @click="loadFeedback">重试</ElButton>
          </div>
          <table v-else-if="feedback.items.length" class="collection-table">
            <thead><tr><th scope="col">论文与反馈</th><th scope="col">处理状态</th></tr></thead>
            <tbody>
              <tr v-for="item in feedback.items" :key="item.id">
                <td>
                  <strong>{{ item.title || '题名待补充' }}</strong>
                  <p>{{ item.note }}</p>
                  <p v-if="item.decision">处理说明 · {{ item.decision }}</p>
                </td>
                <td><span class="activity-state" :class="'activity-state-' + (states[item.state]?.tone || 'quiet')">
                  {{ states[item.state]?.label || item.state }}
                </span></td>
              </tr>
            </tbody>
          </table>
          <p v-else class="account-feedback-message account-muted">暂无反馈。可在论文详情中选择“反馈数据问题”。</p>
        </section>
      </div>
    </template>
  </section>
</template>
