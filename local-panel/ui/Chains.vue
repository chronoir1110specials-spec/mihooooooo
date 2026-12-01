<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { tr } from './locale'

type Machine = {
  id: string
  name: string
  pin: string
  nodes: {
    id: string
    name: string
    protocol: string
    status: string
    internalExit?: boolean
    exitNode?: string
  }[]
}
type Route = {
  entryNode: string
  name: string
  phase: string
  entryPort: number
  exitPort: number
  ownedExit: boolean
  address?: string
  latency?: number
  checked?: string
  error?: string
}
type Chain = {
  id: string
  protocol: string
  deleting: boolean
  routes: Route[]
}
const props = defineProps<{
  machines: Machine[]
  busy: boolean
  task: (f: () => Promise<void>) => Promise<void>
  showQr: (uri: string, name: string) => Promise<void>
  refresh: () => Promise<void>
  api: <T = unknown>(action: string, data?: object) => Promise<T>
}>()
const entry = ref(''),
  exits = ref<string[]>([]),
  reuse = ref<Record<string, string>>({})
const protocol = ref('vless'),
  sni = ref('www.microsoft.com'),
  firstPort = ref('')
const jobs = ref<Chain[]>([])
const eligible = computed(() => props.machines.filter((m) => m.pin))
const landings = computed(() =>
  eligible.value.filter((m) => m.id !== entry.value),
)
watch(entry, () => {
  exits.value = exits.value.filter((id) => id !== entry.value)
})
const ready = computed(
  () =>
    entry.value &&
    exits.value.length &&
    (protocol.value !== 'vless' || sni.value.trim()),
)
async function load() {
  jobs.value = await props.api<Chain[]>('chain-list')
}
onMounted(() => props.task(load))
let submission: { payload: string; key: string } | undefined
async function submit() {
  const selected = {
    entry: entry.value,
    protocol: protocol.value,
    sni: sni.value,
    firstPort: firstPort.value,
    exits: exits.value.map((machine) => ({
      machine,
      node: reuse.value[machine] || '',
    })),
  }
  await props.task(async () => {
    const payload = JSON.stringify(selected)
    if (!submission || submission.payload !== payload)
      submission = { payload, key: crypto.randomUUID().replaceAll('-', '') }
    await props.api('chain-create', { ...selected, key: submission.key })
    submission = undefined
    exits.value = []
    reuse.value = {}
    await props.refresh()
    await load()
  })
}
async function exportQr(job: Chain, route: Route) {
  await props.task(async () => {
    const uri = await props.api<string>('chain-export', {
      key: job.id, entryNode: route.entryNode, format: 'shadowrocket',
    })
    if (!/^(vless|hysteria2):\/\//.test(uri)) throw new Error(tr('请刷新管理台后重试'))
    await props.showQr(uri, route.name)
  })
}
async function action(job: Chain, name: string) {
  if (name === 'chain-remove') {
    try {
      await ElMessageBox.confirm(
        tr('将卸载本组新建的线路与落地实例。复用的 SS 实例会保留。'),
        tr('移除链路'),
        { type: 'warning' },
      )
    } catch {
      return
    }
  }
  await props.task(async () => {
    try {
      if (name === 'chain-export') {
        const content = await props.api<string>(name, { key: job.id })
        const url = URL.createObjectURL(
          new Blob([content], { type: 'application/yaml' }),
        )
        const a = document.createElement('a')
        a.href = url
        a.download = '线路与落地.yaml'
        a.click()
        setTimeout(() => URL.revokeObjectURL(url), 1000)
      } else {
        await props.api(name, { key: job.id })
      }
    } finally {
      await props.refresh()
      await load()
    }
  })
}
</script>
<template>
  <div class="heading">
    <h1>{{ tr('线路与落地') }}</h1>
  </div>
  <section class="panel">
    <el-alert
      v-if="eligible.length < 2"
      type="info"
      :closable="false"
      :title="tr('在机器管理中登记至少两台 VPS，并核对 SSH 指纹。')"
    />
    <el-form label-position="top" :disabled="busy" @submit.prevent="submit">
      <el-form-item :label="tr('线路机')"
        ><el-select v-model="entry" :placeholder="tr('选择入口 VPS')">
          <el-option
            v-for="m in eligible"
            :key="m.id"
            :label="m.name"
            :value="m.id"
          /> </el-select
      ></el-form-item>
      <el-form-item :label="tr('落地机')"
        ><el-select
          v-model="exits"
          multiple
          :multiple-limit="16"
          :placeholder="tr('选择一个或多个出口 VPS')"
        >
          <el-option
            v-for="m in landings"
            :key="m.id"
            :label="m.name"
            :value="m.id"
          /> </el-select
      ></el-form-item>
      <template v-for="m in landings" :key="m.id">
        <el-form-item
          v-if="exits.includes(m.id)"
          :label="m.name + ' · Shadowsocks'"
        >
          <el-select
            v-model="reuse[m.id]"
            clearable
            :placeholder="tr('自动新建独立 SS 实例')"
          >
            <el-option
              v-for="n in m.nodes.filter(
                (n) =>
                  n.protocol === 'shadowsocks' &&
                  n.status === '运行中' &&
                  !n.internalExit &&
                  !n.exitNode,
              )"
              :key="n.id"
              :label="n.name"
              :value="n.id"
            />
          </el-select>
        </el-form-item>
      </template>
      <div class="actions">
        <el-form-item :label="tr('入口协议')"
          ><el-select v-model="protocol" style="width: 225px">
            <el-option value="vless" label="VLESS + REALITY" /><el-option
              value="vless-ws"
              label="VLESS + WS + TLS"
            /><el-option value="hysteria2" label="Hysteria2" /> </el-select
        ></el-form-item>
        <el-form-item v-if="protocol === 'vless'" label="REALITY SNI"
          ><el-input v-model="sni" required
        /></el-form-item>
        <el-form-item :label="tr('入口起始端口')"
          ><el-input
            v-model="firstPort"
            type="number"
            min="1"
            max="65535"
            :placeholder="tr('自动选择空闲端口')"
        /></el-form-item>
      </div>
      <el-button
        type="primary"
        native-type="submit"
        :disabled="!ready || busy"
        :loading="busy"
        >{{ tr('部署并验证链路') }}</el-button
      >
    </el-form>
  </section>
  <section class="panel" v-for="job in jobs" :key="job.id">
    <div class="heading">
      <h2>{{ job.routes[0]?.name.split(' → ')[0] }} · {{ job.protocol }}</h2>
      <div class="actions">
        <el-button
          v-if="!job.deleting"
          :disabled="busy"
          @click="action(job, 'chain-verify')"
          >{{ tr('复测与重试') }}</el-button
        >
        <el-button
          :disabled="
            busy || job.deleting || job.routes.some((r) => r.phase !== '已验证')
          "
          @click="action(job, 'chain-export')"
          >{{ tr('导出入口合集') }}</el-button
        >
        <el-button
          :disabled="busy"
          type="danger"
          plain
          @click="action(job, 'chain-remove')"
          >{{ tr('移除链路') }}</el-button
        >
      </div>
    </div>
    <el-table :data="job.routes"
      ><el-table-column prop="name" :label="tr('链路')" min-width="200" />
      <el-table-column
        prop="entryPort"
        :label="tr('入口端口')"
        width="95"
      /><el-table-column prop="exitPort" :label="tr('落地端口')" width="95" />
      <el-table-column :label="tr('状态')" min-width="115"
        ><template #default="{ row }">{{
          tr(row.phase)
        }}</template></el-table-column
      >
      <el-table-column :label="tr('实测出口')" min-width="200"
        ><template #default="{ row }"
          >{{
            row.error ||
            (row.address ? row.address + ' · ' + row.latency + ' ms' : '—')
          }}<br v-if="row.checked" /><small v-if="row.checked">{{
            new Date(row.checked).toLocaleString()
          }}</small></template
        ></el-table-column
      >
      <el-table-column :label="tr('导出')" width="145">
        <template #default="{row}">
          <el-button link type="primary" :disabled="busy || job.deleting || row.phase !== '已验证'" @click="exportQr(job, row)">
            {{ tr('小火箭二维码') }}
          </el-button>
        </template>
      </el-table-column>
    </el-table>
  </section>
</template>
