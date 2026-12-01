<script setup lang="ts">
import { onMounted, ref } from 'vue'
import QRCode from 'qrcode'
import { tr, language } from './locale'
const info = ref<{
  theme: Record<string, string>
  name: string
  used: number
  quota: number
  expires: string
  nodes: string[]
}>()
const failure = ref(''),
  qr = ref(''),
  base = location.href.replace(/\/portal\/?(?:[?#].*)?$/, '')
onMounted(async () => {
  try {
    const response = await fetch(base + '/info', {
      referrerPolicy: 'no-referrer',
    })
    if (!response.ok) throw new Error(response.statusText)
    info.value = await response.json()
    if (info.value?.theme.accent)
      document.documentElement.style.setProperty(
        '--el-color-primary',
        info.value.theme.accent,
      )
    qr.value = await QRCode.toDataURL(base, { width: 208, margin: 2 })
  } catch (e) {
    failure.value = (e as Error).message
  }
})
</script>
<template>
  <main style="max-width: 860px">
    <div class="heading">
      <h1>{{ tr('订阅链接') }}</h1>
      <el-button @click="language = language === 'en' ? 'zh' : 'en'">{{
        language === 'en' ? '中文' : 'English'
      }}</el-button>
    </div>
    <el-alert v-if="failure" :title="failure" type="error" />
    <section v-if="info" class="panel">
      <div class="heading">
        <h2>{{ info.name }}</h2>
        <a :href="info.nodes.length ? base : undefined" download="nodes.yaml"
          ><el-button type="primary" :disabled="!info.nodes.length">{{
            tr('下载 Mihomo YAML')
          }}</el-button></a
        >
      </div>
      <el-descriptions border :column="1"
        ><el-descriptions-item :label="tr('用量 / 配额')"
          >{{ (info.used / 1e6).toFixed(1) }} MB /
          {{
            info.quota ? (info.quota / 1e6).toFixed(1) + ' MB' : tr('不限')
          }}</el-descriptions-item
        ><el-descriptions-item :label="tr('到期时间')">{{
          info.expires || tr('不限')
        }}</el-descriptions-item
        ><el-descriptions-item :label="tr('节点')">{{
          info.nodes.join(' · ') || tr('等待节点同步')
        }}</el-descriptions-item></el-descriptions
      ><img
        :src="qr"
        width="208"
        height="208"
        :alt="tr('订阅二维码')"
      /><el-input :model-value="base" readonly />
    </section>
  </main>
</template>
