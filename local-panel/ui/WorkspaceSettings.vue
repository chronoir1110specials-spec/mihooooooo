<script setup lang="ts">
import { tr } from './locale'
import { ref, onMounted } from 'vue'
import { ElMessageBox } from 'element-plus'
const p = defineProps<{
  api: <T = unknown>(a: string, d?: object) => Promise<T>
}>()
const detail = ref(''),
  themeURL = ref(''),
  themeText = ref(''),
  storage = ref(0),
  keys = ref(''),
  loading = ref(false)
async function run(fn: () => Promise<void>) {
  if (loading.value) return
  loading.value = true
  detail.value = ''
  try {
    await fn()
  } catch (e) {
    detail.value = (e as Error).message
  } finally {
    loading.value = false
  }
}
async function refresh() {
  const d = await p.api<{ storageBytes: number; theme: object }>('catalog')
  storage.value = d.storageBytes
  themeText.value = JSON.stringify(
    d.theme && Object.keys(d.theme).length
      ? d.theme
      : { accent: '#316b61', rail: '#162c26' },
    null,
    2,
  )
}
onMounted(() => run(refresh))
function apply(theme: Record<string, string>) {
  for (const [key, css] of Object.entries({
    accent: '--el-color-primary',
    rail: '--rail',
    panel: '--panel',
    background: '--page',
  })) {
    if (theme[key]) document.documentElement.style.setProperty(css, theme[key])
  }
  localStorage.setItem('vps-palette', JSON.stringify(theme))
}
async function cleanup() {
  try {
    await ElMessageBox.confirm(
      '清除本地事件和历史采样？用户额度计数将保留。',
      '清理记录',
    )
  } catch {
    return
  }
  await run(async () => {
    await p.api('cleanup')
    await refresh()
  })
}
</script>
<template>
  <section class="panel settings">
    <h2>{{ tr('主题配置') }}</h2>
    <el-form label-position="top"
      ><el-form-item :label="tr('主题 JSON')"
        ><el-input
          v-model="themeText"
          type="textarea"
          :rows="4" /></el-form-item
      ><el-form-item :label="tr('导入远程主题')"
        ><el-input v-model="themeURL" placeholder="https://"
          ><template #append
            ><el-button
              :disabled="loading"
              @click="
                run(async () => {
                  themeText = JSON.stringify(
                    await api('theme-fetch', { url: themeURL }),
                    null,
                    2,
                  )
                })
              "
              >{{ tr('读取') }}</el-button
            ></template
          ></el-input
        ></el-form-item
      ><el-button
        :disabled="loading"
        @click="
          run(async () => {
            const t = await api<Record<string, string>>('theme-save', {
              theme: JSON.parse(themeText),
            })
            apply(t)
          })
        "
        >{{ tr('应用主题') }}</el-button
      ></el-form
    >
  </section>
  <section class="panel settings">
    <h2>{{ tr('资料库维护') }}</h2>
    <p>{{ (storage / 1024).toFixed(1) }} KiB</p>
    <div class="actions">
      <el-button
        :disabled="loading"
        @click="
          run(async () => {
            storage = await api<number>('compact')
          })
        "
        >{{ tr('整理存储') }}</el-button><el-button
        type="danger"
        plain
        :disabled="loading"
        @click="cleanup"
        >{{ tr('清理事件与采样') }}</el-button
      >
    </div>
  </section>
  <section class="panel settings">
    <h2>{{ tr('REALITY 密钥工具') }}</h2>
    <el-button
      :disabled="loading"
      @click="
        run(async () => {
          keys = JSON.stringify(await api('keygen'), null, 2)
        })
      "
      >{{ tr('生成新密钥') }}</el-button
    >
    <pre v-if="keys">{{ keys }}</pre>
  </section>
  <el-alert v-if="detail" type="error" :title="detail" />
</template>
