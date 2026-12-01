<script setup lang="ts">
import { tr } from './locale'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import QRCode from 'qrcode'

type Item = Record<string, any>
const props = defineProps<{
  page: string
  machines: Item[]
  sharePort: number
  api: <T = unknown>(action: string, data?: object) => Promise<T>
}>()
const catalog = reactive<{
  geo: Record<string, number>
  rules: Item[]
  schedules: Item[]
  users: Item[]
  templates: Item[]
  certs: Item[]
  channels: Item[]
  samples: Item[]
  events: Item[]
  preferences: Item
}>({
  geo: {},
  rules: [],
  schedules: [],
  users: [],
  templates: [],
  certs: [],
  channels: [],
  samples: [],
  events: [],
  preferences: {},
})
const targets = computed(() =>
  props.machines.flatMap((m) =>
    m.nodes.map((n: Item) => ({ ...n, machine: m.name })),
  ),
)
const tabs: Record<string, string> = {
  订阅用户: 'users',
  配置模板: 'templates',
  证书中心: 'certs',
  通知渠道: 'channels',
  '规则与 GeoData': 'rules',
  通知计划: 'schedules',
}
const notificationChannels = computed(() => catalog.channels)
const clientTemplates = computed(() =>
  catalog.templates.filter((t) => t.kind === 'client'),
)
const items = computed(() => catalog[tabs[props.page] as 'users'] || [])
const dialog = ref(false),
  alert = ref(''),
  busy = ref(false),
  link = ref(''),
  qr = ref(''),
  linkOpen = ref(false)
const form = ref<Item>({}),
  mode = ref('')
const prefs = reactive({
  auto: false,
  path: 'sub',
  publicBase: '',
  thresholds: [80, 95, 100],
})
const net = reactive({
  id: '',
  token: '',
  protocol: 'wireguard',
  via: '',
  jwt: '',
  accept: false,
  name: 'WARP',
})
const geo = reactive({ kind: 'geoip', query: '', result: [] as string[] })
const report = ref('')
async function integration(op: string) {
  try {
    await ElMessageBox.confirm(
      op === 'warp'
        ? '同意 Cloudflare WARP 服务条款并为此工作区注册？'
        : '在选定 VPS 执行 Tunnel 操作？',
      '网络集成',
    )
  } catch {
    return
  }
  return act(async () => {
    if (op === 'warp') {
      await props.api('warp', { ...net, accept: true })
      report.value = 'WARP 出站已保存为服务端模板'
      net.jwt = ''
    } else {
      report.value = await props.api<string>('tunnel', {
        id: net.id,
        operation: op,
        token: net.token,
      })
      net.token = ''
    }
    await load()
  })
}
const channels = [
  'online',
  'error',
  'cert-renew',
  'cert-error',
  'node-quota-80',
  'node-quota-95',
  'node-quota-100',
  'node-expiring',
  'user-quota-80',
  'user-quota-95',
  'user-quota-100',
  'user-expired',
]
async function load() {
  Object.assign(catalog, await props.api('catalog'))
  Object.assign(
    prefs,
    { auto: false, path: 'sub', publicBase: '' },
    catalog.preferences,
  )
}
async function act(fn: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  alert.value = ''
  try {
    await fn()
  } catch (e) {
    alert.value = String(e instanceof Error ? e.message : e)
  } finally {
    busy.value = false
  }
}
onMounted(() => act(load))
watch(
  () => props.page,
  () => {
    dialog.value = false
    linkOpen.value = false
    alert.value = ''
    act(load)
  },
)
function edit(m: string, row: Item = {}) {
  mode.value = m
  form.value = {
    name: '',
    key: row.id || '',
    enabled: true,
    nodes: [],
    quotaGB: 0,
    expires: '',
    tags: '',
    regions: '',
    protocols: '',
    pattern: '',
    kind: 'client',
    template: '',
    body: 'proxy-groups:\n  - name: VPS\n    type: select\n    proxies: [$NODES]\nrules:\n  - MATCH,VPS',
    provider: 'cloudflare',
    credentials: '{}',
    pem: '',
    privateKey: '',
    url: '',
    events: [],
    text: '',
    behavior: 'domain',
    interval: 1440,
    channel: '',
    ...JSON.parse(JSON.stringify(row)),
  }
  if (row.filters)
    for (const k of ['regions', 'tags', 'protocols'])
      form.value[k] = (row.filters[k] || []).join(',')
  form.value.pattern = row.filters?.pattern || ''
  form.value.quotaGB = (row.quota || 0) / 1e9
  dialog.value = true
  alert.value = ''
}
function submit() {
  return act(async () => {
    const data = { ...form.value }
    if (mode.value === 'user-save') {
      data.quota = Math.round(data.quotaGB * 1e9)
      data.filters = { pattern: data.pattern }
      for (const k of ['regions', 'tags', 'protocols'])
        data.filters[k] = data[k]
          .split(',')
          .map((x: string) => x.trim())
          .filter(Boolean)
      data.expires = data.expires ? new Date(data.expires).toISOString() : ''
    }
    if (mode.value === 'cert-save')
      data.credentials = JSON.parse(data.credentials)
    await props.api(mode.value, data)
    dialog.value = false
    await load()
  })
}
async function move(row: Item) {
  const ids = items.value.map((r) => r.id),
    i = ids.indexOf(row.id)
  if (i < 1) return
  ;[ids[i], ids[i - 1]] = [ids[i - 1], ids[i]]
  return act(async () => {
    await props.api('reorder', { group: tabs[props.page], keys: ids })
    await load()
  })
}
async function cmd(action: string, row: Item) {
  if (
    action.endsWith('delete') ||
    action.endsWith('rotate') ||
    action.endsWith('reset') ||
    action === 'cert-issue' ||
    action === 'channel-test' ||
    action === 'schedule-run'
  ) {
    try {
      await ElMessageBox.confirm(
        '对「' + row.name + '」执行选中的操作？',
        '确认操作',
        { confirmButtonText: '继续', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  return act(async () => {
    if (action === 'user-link') {
      const token = await props.api<string>(action, { key: row.id })
      link.value =
        (catalog.preferences.publicBase ||
          'http://127.0.0.1:' + props.sharePort) +
        '/' +
        (catalog.preferences.path || 'sub') +
        '/' +
        token
      qr.value = await QRCode.toDataURL(link.value, { width: 220, margin: 2 })
      linkOpen.value = true
    } else {
      await props.api(action, { key: row.id })
      await load()
    }
  })
}
function refreshAll() {
  return act(async () => {
    for (const m of props.machines.filter((m) => m.pin && m.nodes.length)) {
      await props.api('collect', { id: m.id })
    }
    await load()
  })
}
const mb = (v: number) => ((v || 0) / 1e6).toFixed(1) + ' MB'
const userBytes = (row: Item) =>
  Object.values(row.usage || {}).reduce<number>((a, b) => a + Number(b), 0)
function clearCode() {
  link.value = ''
  qr.value = ''
}
</script>
<template>
  <el-alert v-if="alert" type="error" :title="alert" :closable="false" />
  <div class="heading">
    <div>
      <h1>{{ tr(page) }}</h1>
    </div>
    <div class="actions">
      <el-button
        v-if="page === '流量与事件'"
        :loading="busy"
        @click="refreshAll"
        >{{ tr('采集流量') }}</el-button
      >
      <el-button v-if="page === '证书中心'" @click="edit('cert-import')">{{
        tr('导入 PEM')
      }}</el-button>
      <el-button
        v-if="tabs[page]"
        type="primary"
        @click="
          edit(
            (
              {
                订阅用户: 'user-save',
                配置模板: 'template-save',
                证书中心: 'cert-save',
                通知渠道: 'channel-save',
                '规则与 GeoData': 'rules-save',
                通知计划: 'schedule-save',
              } as Record<string, string>
            )[page],
          )
        "
        >{{ tr(page === '证书中心' ? '新增 ACME 证书' : '新增') }}</el-button
      >
    </div>
  </div>
  <section v-if="tabs[page]" class="panel">
    <el-table :data="items" :empty-text="tr('暂无记录')"
      ><el-table-column prop="name" :label="tr('名称')" min-width="150" />
      <template v-if="page === '订阅用户'"
        ><el-table-column :label="tr('用量 / 配额')" min-width="150"
          ><template #default="{ row }"
            >{{ mb(userBytes(row)) }} /
            {{ row.quota ? mb(row.quota) : '不限' }}</template
          ></el-table-column
        ><el-table-column :label="tr('授权')" min-width="130"
          ><template #default="{ row }"
            >{{ row.enabled ? '启用' : '停用' }} · {{ row.nodes.length
            }}{{ tr('个指定节点') }}</template
          ></el-table-column
        ></template
      >
      <el-table-column
        v-if="page === '配置模板'"
        prop="kind"
        :label="tr('应用范围')"
      /><template v-if="page === '证书中心'"
        ><el-table-column prop="provider" :label="tr('来源')" /><el-table-column
          prop="expires"
          :label="tr('到期时间')"
          min-width="190"
      /></template>
      <el-table-column
        v-if="page === '通知计划'"
        prop="interval"
        :label="tr('周期（分钟）')"
      /><el-table-column
        v-if="page === '规则与 GeoData'"
        prop="behavior"
        :label="tr('规则类型')"
      />
      <el-table-column :label="tr('操作')" min-width="180"
        ><template #default="{ row }">
          <template v-if="page === '规则与 GeoData'"
            ><el-button link @click="edit('rules-save', row)">{{
              tr('编辑规则')
            }}</el-button
            ><el-button
              link
              @click="
                report =
                  (catalog.preferences.publicBase ||
                    'http://127.0.0.1:' + sharePort) +
                  '/rules/' +
                  row.digest +
                  '.mrs'
              "
              >{{ tr('显示 MRS 地址') }}</el-button
            ></template
          >
          <template v-if="page === '通知计划'"
            ><el-button link @click="edit('schedule-save', row)">{{
              tr('编辑')
            }}</el-button
            ><el-button link @click="cmd('schedule-run', row)">{{
              tr('执行一次')
            }}</el-button></template
          >
          <template v-if="page === '订阅用户'"
            ><el-button link @click="edit('user-save', row)">{{
              tr('编辑')
            }}</el-button
            ><el-button link type="primary" @click="cmd('user-link', row)">{{
              tr('订阅码')
            }}</el-button
            ><el-button link @click="cmd('user-rotate', row)">{{
              tr('轮换链接')
            }}</el-button
            ><el-button link @click="cmd('user-reset', row)">{{
              tr('流量归零')
            }}</el-button></template
          >
          <el-button
            v-if="page === '配置模板'"
            link
            @click="edit('template-save', row)"
            >{{ tr('编辑') }}</el-button
          >
          <el-button
            v-if="page === '证书中心' && row.provider !== 'import'"
            link
            @click="cmd('cert-issue', row)"
            >{{ tr('签发 / 续期') }}</el-button
          >
          <template v-if="page === '通知渠道'"
            ><el-button link @click="edit('channel-save', row)">{{
              tr('编辑')
            }}</el-button
            ><el-button link @click="cmd('channel-test', row)">{{
              tr('发送测试')
            }}</el-button></template
          >
          <el-button
            v-if="page !== '通知计划'"
            link
            :disabled="items[0]?.id === row.id"
            @click="move(row)"
            >{{ tr('上移') }}</el-button><el-button
            link
            type="danger"
            @click="
              cmd(
                (
                  {
                    订阅用户: 'user',
                    配置模板: 'template',
                    证书中心: 'cert',
                    通知渠道: 'channel',
                    '规则与 GeoData': 'rules',
                    通知计划: 'schedule',
                  } as Record<string, string>
                )[page] + '-delete',
                row,
              )
            "
            >{{ tr('删除') }}</el-button
          >
        </template></el-table-column
      ></el-table
    >
    <p v-if="page === '订阅用户'">
      {{ tr('保存后，在机器详情中同步授权。启用后台采集时会定期同步。') }}
    </p>
  </section>
  <el-alert v-if="report" :title="report" type="info" @close="report = ''" />
  <section v-if="page === '规则与 GeoData'" class="panel">
    <h2>{{ tr('GeoData 标签') }}</h2>
    <div class="actions spaced">
      <el-select v-model="geo.kind" style="width: 130px"
        ><el-option value="geoip" /><el-option value="geosite" /><el-option
          value="mmdb" /><el-option value="asn" /></el-select
      ><el-button
        :disabled="busy"
        @click="
          act(async () => {
            await api('geo-update', { kind: geo.kind })
            await load()
            report = '标签已更新'
          })
        "
        >{{ tr('更新索引') }}</el-button
      >
    </div>
    <p>{{ catalog.geo[geo.kind] || 0 }}{{ tr('个标签') }}</p>
    <el-input
      v-model="geo.query"
      :placeholder="tr('搜索地区或站点标签')"
      @keyup.enter="
        act(async () => {
          geo.result = await api<string[]>('geo-search', geo)
        })
      "
      ><template #append
        ><el-button
          @click="
            act(async () => {
              geo.result = await api<string[]>('geo-search', geo)
            })
          "
          >{{ tr('搜索') }}</el-button
        ></template
      ></el-input
    >
    <p>{{ geo.result.join(' · ') }}</p>
  </section>
  <template v-if="page === '网络集成'"
    ><section class="panel settings">
      <h2>{{ tr('WARP 出站') }}</h2>
      <el-form label-position="top"
        ><el-form-item :label="tr('模板名称')"
          ><el-input v-model="net.name" /></el-form-item
        ><el-form-item :label="tr('注册来源')"
          ><el-select v-model="net.via" clearable :placeholder="tr('本机')"
            ><el-option
              v-for="m in machines"
              :key="m.id"
              :label="m.name"
              :value="m.id" /></el-select></el-form-item
        ><el-form-item :label="tr('隧道协议')"
          ><el-radio-group v-model="net.protocol"
            ><el-radio-button value="wireguard">WireGuard</el-radio-button
            ><el-radio-button value="masque"
              >MASQUE</el-radio-button
            ></el-radio-group
          ></el-form-item
        ><el-form-item :label="tr('Zero Trust JWT（可选）')"
          ><el-input v-model="net.jwt" type="password" /></el-form-item
        ><el-button
          type="primary"
          :loading="busy"
          @click="integration('warp')"
          >{{ tr('注册并生成出站模板') }}</el-button
        ></el-form
      >
    </section>
    <section class="panel settings">
      <h2>Cloudflare Tunnel</h2>
      <el-form label-position="top"
        ><el-form-item label="VPS"
          ><el-select v-model="net.id"
            ><el-option
              v-for="m in machines"
              :key="m.id"
              :value="m.id"
              :label="m.name" /></el-select></el-form-item
        ><el-form-item label="Tunnel Token"
          ><el-input v-model="net.token" type="password"
        /></el-form-item>
        <div class="actions">
          <el-button
            type="primary"
            :disabled="busy || !net.id || !net.token"
            @click="integration('install')"
            >{{ tr('部署') }}</el-button><el-button
            :disabled="busy || !net.id"
            @click="integration('status')"
            >{{ tr('状态') }}</el-button
          ><el-button
            type="danger"
            plain
            :disabled="busy || !net.id"
            @click="integration('remove')"
            >{{ tr('卸载') }}</el-button
          >
        </div></el-form
      >
    </section></template
  >
  <template v-if="page === '流量与事件'"
    ><section class="panel">
      <h2>{{ tr('节点采样') }}</h2>
      <el-table :data="catalog.samples" max-height="340"
        ><el-table-column :label="tr('时间')" min-width="160"
          ><template #default="{ row }">{{
            new Date(row.at * 1000).toLocaleString()
          }}</template></el-table-column
        ><el-table-column prop="machine" :label="tr('机器')" /><el-table-column
          prop="name"
          :label="tr('节点')"
        /><el-table-column :label="tr('上传 / 下载')"
          ><template #default="{ row }"
            >{{ mb(row.up) }} / {{ mb(row.down) }}</template
          ></el-table-column
        ></el-table
      >
    </section>
    <section class="panel">
      <h2>{{ tr('最近事件') }}</h2>
      <el-table :data="catalog.events" max-height="340"
        ><el-table-column
          prop="time"
          :label="tr('时间')"
          min-width="190" /><el-table-column
          prop="kind"
          :label="tr('操作')" /><el-table-column
          prop="message"
          :label="tr('详情')"
      /></el-table></section
  ></template>
  <section v-if="page === '任务与订阅设置'" class="panel settings">
    <el-form label-position="top"
      ><el-form-item :label="tr('后台任务')"
        ><el-switch
          v-model="prefs.auto"
          :active-text="
            tr('解锁期间定时采集、同步授权、检查续期')
          " /></el-form-item
      ><el-form-item :label="tr('流量告警阈值（%）')"
        ><el-select v-model="prefs.thresholds" multiple allow-create filterable
          ><el-option
            v-for="n in [50, 70, 80, 90, 95, 100]"
            :key="n"
            :value="n" /></el-select></el-form-item
      ><el-form-item :label="tr('订阅路径')"
        ><el-input v-model="prefs.path" /></el-form-item
      ><el-form-item :label="tr('订阅公开地址')"
        ><el-input
          v-model="prefs.publicBase"
          :placeholder="tr('https://订阅域名')"
        /><small
          >{{
            tr(
              '留空使用本机回环地址。供手机访问时，将此地址反向代理至订阅端口',
            )
          }}{{ sharePort }}。</small
        ></el-form-item
      ><el-button
        type="primary"
        :loading="busy"
        @click="
          act(async () => {
            await api('preferences', prefs)
            await load()
          })
        "
        >{{ tr('保存设置') }}</el-button
      ></el-form
    >
  </section>
  <el-dialog
    v-model="dialog"
    :title="tr('配置')"
    width="min(590px,94vw)"
    destroy-on-close
    ><el-form label-position="top" @submit.prevent="submit"
      ><el-form-item :label="tr('名称')"
        ><el-input v-model="form.name" required
      /></el-form-item>
      <template v-if="mode === 'user-save'"
        ><el-form-item :label="tr('启用授权')"
          ><el-switch v-model="form.enabled" /></el-form-item
        ><el-form-item :label="tr('指定节点')"
          ><el-select v-model="form.nodes" multiple filterable
            ><el-option
              v-for="n in targets.filter(
                (n) => !['snell', 'sudoku'].includes(n.protocol),
              )"
              :key="n.id"
              :label="n.machine + ' / ' + n.name"
              :value="n.id" /></el-select
        ></el-form-item>
        <div class="pair">
          <el-form-item :label="tr('额度（GB，0 为不限）')"
            ><el-input-number v-model="form.quotaGB" :min="0" /></el-form-item
          ><el-form-item :label="tr('到期时间')"
            ><el-date-picker v-model="form.expires" type="datetime"
          /></el-form-item>
        </div>
        <el-collapse
          ><el-collapse-item :title="tr('动态授权条件')"
            ><el-form-item
              v-for="[key, label] in [
                ['regions', '地区'],
                ['tags', '标签'],
                ['protocols', '协议'],
                ['pattern', '名称正则'],
              ]"
              :key="key"
              :label="tr(label)"
              ><el-input
                v-model="form[key]"
                :placeholder="
                  tr('多个值用英文逗号分隔')
                " /></el-form-item></el-collapse-item></el-collapse
        ><el-form-item :label="tr('订阅模板')"
          ><el-select v-model="form.template" clearable
            ><el-option
              v-for="t in clientTemplates"
              :key="t.id"
              :value="t.id"
              :label="t.name" /></el-select></el-form-item
      ></template>
      <template v-if="mode === 'schedule-save'"
        ><el-form-item :label="tr('通知渠道')"
          ><el-select v-model="form.channel"
            ><el-option
              v-for="c in notificationChannels"
              :key="c.id"
              :label="c.name"
              :value="c.id" /></el-select></el-form-item
        ><el-form-item :label="tr('间隔（分钟）')"
          ><el-input-number v-model="form.interval" :min="1" /></el-form-item
      ></template>
      <template v-if="mode === 'rules-save'"
        ><el-form-item :label="tr('规则类型')"
          ><el-radio-group v-model="form.behavior"
            ><el-radio-button value="domain">{{ tr('域名') }}</el-radio-button
            ><el-radio-button value="ipcidr"
              >IP CIDR</el-radio-button
            ></el-radio-group
          ></el-form-item
        ><el-form-item :label="tr('每行一条规则')"
          ><el-input
            v-model="form.text"
            type="textarea"
            :rows="9" /></el-form-item
      ></template>
      <template v-if="mode === 'template-save'"
        ><el-form-item :label="tr('模板范围')"
          ><el-radio-group v-model="form.kind"
            ><el-radio-button value="client">{{
              tr('客户端订阅')
            }}</el-radio-button
            ><el-radio-button value="server">{{
              tr('服务端分流')
            }}</el-radio-button></el-radio-group
          ></el-form-item
        ><el-form-item label="YAML"
          ><el-input
            v-model="form.body"
            type="textarea"
            :rows="12" /></el-form-item
      ></template>
      <template v-if="mode === 'cert-import'"
        ><el-form-item :label="tr('证书 PEM')"
          ><el-input
            v-model="form.pem"
            type="textarea"
            :rows="5" /></el-form-item
        ><el-form-item :label="tr('私钥 PEM')"
          ><el-input
            v-model="form.privateKey"
            type="textarea"
            :rows="5" /></el-form-item
      ></template>
      <template v-if="mode === 'cert-save'"
        ><el-form-item :label="tr('域名')"
          ><el-input v-model="form.domain" required /></el-form-item
        ><el-form-item :label="tr('ACME 账户邮箱')"
          ><el-input v-model="form.email" type="email" required /></el-form-item
        ><el-form-item :label="tr('验证方式')"
          ><el-select v-model="form.provider"
            ><el-option
              v-for="k in ['cloudflare', 'alidns', 'dnspod', 'http']"
              :key="k"
              :value="k" /></el-select></el-form-item
        ><el-form-item
          v-if="form.provider !== 'http'"
          :label="tr('DNS 凭据（lego 提供商环境变量，JSON）')"
          ><el-input v-model="form.credentials" type="textarea" /></el-form-item
        ><el-checkbox v-model="form.staging">{{
          tr('使用 ACME 测试环境')
        }}</el-checkbox></template
      >
      <template v-if="mode === 'channel-save'"
        ><el-form-item :label="tr('通知地址（Apprise URL）')"
          ><el-input
            v-model="form.url"
            type="password"
            show-password
            :placeholder="
              tr('Telegram、Discord、Bark、SMTP 或自定义 Webhook')
            " /></el-form-item
        ><el-form-item :label="tr('接收事件（留空表示全部）')"
          ><el-select v-model="form.events" multiple
            ><el-option
              v-for="k in channels"
              :key="k"
              :value="k" /></el-select></el-form-item
        ><el-switch v-model="form.enabled" :active-text="tr('启用通知')"
      /></template>
      <el-alert v-if="alert" :title="alert" type="error" />
      <div class="actions">
        <el-button @click="dialog = false">{{
          tr('取消')
        }}</el-button><el-button
          type="primary"
          native-type="submit"
          :loading="busy"
          >{{ tr('保存') }}</el-button
        >
      </div>
    </el-form></el-dialog
  >
  <el-dialog
    v-model="linkOpen"
    :title="tr('订阅链接')"
    width="min(490px,92vw)"
    @closed="clearCode"
    ><img :src="qr" :alt="tr('订阅二维码')" width="220" height="220" /><el-input
      :model-value="link"
      readonly
    />
    <p v-if="link.startsWith('http://127.0.0.1')">
      {{ tr('此地址仅供本机使用。手机访问需要可达的订阅地址。') }}
    </p>
    <a :href="link + '/portal'" target="_blank" rel="noreferrer">{{
      tr('打开用户订阅页')
    }}</a></el-dialog
  >
</template>
