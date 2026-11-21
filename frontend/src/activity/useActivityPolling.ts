import { onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { messageOf } from './activity-state'

/** 保留已显示的数据，任务更新后用新请求覆盖轮询，离开路由或隐藏页面时停止轮询。 */
export function useActivityPolling<T>(read: () => Promise<T>, active: (data: T) => boolean, interval: number, enabled: boolean) {
  const data = shallowRef<T>()
  const loading = ref(false)
  const error = ref('')
  let timer: ReturnType<typeof setTimeout> | undefined
  let version = 0
  let disposed = false
  let reading = false

  async function refresh(mode: 'manual' | 'background' | 'after-change' = 'manual') {
    if (!enabled || disposed || (reading && (mode === 'background' || mode === 'manual' && loading.value))) return
    clearTimeout(timer)
    const current = ++version
    reading = true
    loading.value = mode !== 'background'
    error.value = ''
    try {
      const result = await read()
      if (current !== version) return
      data.value = result
      if (active(result) && !document.hidden) timer = setTimeout(() => refresh('background'), interval)
    } catch (problem) {
      if (current === version) error.value = messageOf(problem)
    } finally {
      if (current === version) {
        reading = false
        loading.value = false
      }
    }
  }

  function visibilityChanged() {
    if (document.hidden) clearTimeout(timer)
    else if (!data.value) void refresh()
    else if (active(data.value)) void refresh('background')
  }

  onMounted(() => {
    if (!enabled) return
    document.addEventListener('visibilitychange', visibilityChanged)
    void refresh()
  })
  onBeforeUnmount(() => {
    disposed = true
    version++
    clearTimeout(timer)
    document.removeEventListener('visibilitychange', visibilityChanged)
  })
  return { data, loading, error, refresh }
}
