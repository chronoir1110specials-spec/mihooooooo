<script setup lang="ts">
import { tr, language } from './locale'
import en from 'element-plus/es/locale/lang/en'
import zh from 'element-plus/es/locale/lang/zh-cn'
import QRCode from 'qrcode'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { defineAsyncComponent } from 'vue'
const Overview = defineAsyncComponent(() => import('./Overview.vue'))
import SshSettings from './SshSettings.vue'
import WorkspaceSettings from './WorkspaceSettings.vue'
import Chains from './Chains.vue'
import QrGenerator from './QrGenerator.vue'
import InstanceDialog from './InstanceDialog.vue'
import ControlCenter from './ControlCenter.vue'
import companionCutout from './dorothy/original.webp?inline'
import welcomeCutout from './guide/welcome.webp?inline'
import { ElMessageBox } from 'element-plus'
import {
  Monitor,
  Grid,
  Connection,
  Lock,
  Download,
  Upload,
  SetUp,
  Plus,
  Key,
  Collection,
  User,
  Tickets,
  Message,
  DataLine,
  Document,
  Timer,
} from '@element-plus/icons-vue'

type NodeRecord = {
  internalExit?: boolean
  exitNode?: string
  name: string
  checked: string
  id: string
  protocol: string
  port: number
  status: string
}
type Machine = {
  id: string
  name: string
  host: string
  port: number
  user: string
  auth: string
  keyfile: string
  hasPrivateKey?: boolean
  keyName?: string
  sshPending: boolean
  expires: string
  quotaGB: number
  region: string
  tags: string[]
  pin: string
  nodes: NodeRecord[]
}
const initial = () => ({
  id: '',
  name: '',
  host: '',
  port: 22,
  user: 'root',
  auth: 'key',
  keyfile: '',
  privateKey: '',
  keyName: '',
  secret: '',
  expires: '',
  quotaGB: 0,
  region: '',
  tags: [] as string[],
})
const form = reactive(initial())
const sshKeyInput = ref<HTMLInputElement>()
const pasteKeyOpen = ref(false)
const machines = ref<Machine[]>([]),
  selected = ref(''),
  editing = ref(false)
const machine = computed(() =>
  machines.value.find((m) => m.id === selected.value),
)
const editingMachine = computed(() =>
  form.id ? machines.value.find((m) => m.id === form.id) : undefined,
)
const ready = ref(false),
  unlocked = ref(false),
  exists = ref(false),
  master = ref('')
const message = ref(''),
  failed = ref(false),
  busy = ref(false),
  candidate = ref('')
const protocol = ref('vless'),
  nodePort = ref(443),
  sni = ref('www.microsoft.com')
const sharePort = ref(8766)
const protocols: Record<string, string> = {
  vless: 'VLESS + REALITY',
  hysteria2: 'Hysteria2',
  'vless-ws': 'VLESS + WebSocket + TLS',
  vmess: 'VMess',
  trojan: 'Trojan',
  shadowsocks: 'Shadowsocks',
  anytls: 'AnyTLS',
  tuic: 'TUIC',
  mieru: 'Mieru',
  trusttunnel: 'TrustTunnel',
  shadowquic: 'ShadowQUIC',
  snell: 'Snell',
  sudoku: 'Sudoku',
  http: 'HTTP',
  socks: 'SOCKS5',
  mixed: 'Mixed',
}
const label = (p: string) => protocols[p] || p
const credentials = reactive({ current: '', password: '' })
const batchReport = ref(''),
  batchVersion = ref('')
async function batchUpgrade() {
  if (!(await confirmed('逐一升级选中的节点，每个服务会重启。'))) return
  return task(async () => {
    const report: string[] = []
    for (const m of machines.value) {
      for (const n of m.nodes.filter((n) => selections.value.includes(n.id))) {
        try {
          const v = await api<string>('service', {
            id: m.id,
            nodeId: n.id,
            operation: 'upgrade',
            version: batchVersion.value,
          })
          report.push(n.name + ' · ' + v)
        } catch (e) {
          report.push(n.name + ' · ' + (e as Error).message)
        }
      }
    }
    batchReport.value = report.join('\n')
    await refresh()
  })
}
async function rekey() {
  if (!(await confirmed('更换资料库主密码？已有备份仍需要原密码。'))) return
  return task(async () => {
    await api('change-password', credentials)
    credentials.current = ''
    credentials.password = ''
    message.value = '主密码已更新'
  })
}
const codeOpen = ref(false),
  codeImage = ref(''),
  codeText = ref(''),
  codeName = ref('')
const inspectNode = ref<NodeRecord>(),
  inspectOpen = ref(false)
const section = ref('机器管理')
const artworks = {
  '135842873': { id: 'fan-135842873', title: "无题", credit: "赤兔和风中", source: 'https://www.pixiv.net/artworks/135842873', w: '265px', pos: '50% 4%', load: () => import('./dorothy/fan-135842873.webp?inline') },
  '108659676': { id: 'fan-108659676', title: "ドロシー", credit: "くう", source: 'https://www.pixiv.net/artworks/108659676', w: '255px', pos: '54% 4%', load: () => import('./dorothy/fan-108659676.webp?inline') },
  '107750524': { id: 'fan-107750524', title: "バレリーナ·ドロシー", credit: "YOYA", source: 'https://www.pixiv.net/artworks/107750524', w: '245px', pos: '50% 9%', load: () => import('./dorothy/fan-107750524.webp?inline') },
  '140233961': { id: 'fan-140233961', title: "New Year Dorothy", credit: "NariJade", source: 'https://www.pixiv.net/artworks/140233961', w: '265px', pos: '50% 8%', load: () => import('./dorothy/fan-140233961.webp?inline') },
  '138462136': { id: 'fan-138462136', title: "NIKKE_Dorothy", credit: "IKA", source: 'https://www.pixiv.net/artworks/138462136', w: '340px', pos: '52% 9%', load: () => import('./dorothy/fan-138462136.webp?inline') },
  '139891756': { id: 'fan-139891756', title: "ドロシー", credit: "Dongyu", source: 'https://www.pixiv.net/artworks/139891756', w: '228px', pos: '50% 18%', load: () => import('./dorothy/fan-139891756.webp?inline') },
  '123029238': { id: 'fan-123029238', title: "ドロシー", credit: "DL", source: 'https://www.pixiv.net/artworks/123029238', w: '265px', pos: '48% 17%', load: () => import('./dorothy/fan-123029238.webp?inline') },
  '114021041': { id: 'fan-114021041', title: "ドロシーちゃん", credit: "ルリ", source: 'https://www.pixiv.net/artworks/114021041', w: '440px', pos: '46% 18%', load: () => import('./dorothy/fan-114021041.webp?inline') },
  '125671331': { id: 'fan-125671331', title: "Request_8", credit: "RUHEE ルヒ", source: 'https://www.pixiv.net/artworks/125671331', w: '365px', pos: '50% 35%', load: () => import('./dorothy/fan-125671331.webp?inline') },
  '116448817': { id: 'fan-116448817', title: "22日目 ドロシー", credit: "咸鱼猫_Nyako", source: 'https://www.pixiv.net/artworks/116448817', w: '460px', pos: '48% 50%', load: () => import('./dorothy/fan-116448817.webp?inline') },
  '114734026': { id: 'fan-114734026', title: "doro", credit: "Red cucumber", source: 'https://www.pixiv.net/artworks/114734026', w: '275px', pos: '54% 12%', load: () => import('./dorothy/fan-114734026.webp?inline') },
  '105888696': { id: 'fan-105888696', title: "Dorothy: Starry Sky", credit: "Ronal1710", source: 'https://www.pixiv.net/artworks/105888696', w: '500px', pos: '36% 50%', load: () => import('./dorothy/fan-105888696.webp?inline') },
  '120242634': { id: 'fan-120242634', title: "10日目, ドロシー", credit: "silvertsuki", source: 'https://www.pixiv.net/artworks/120242634', w: '260px', pos: '48% 6%', load: () => import('./dorothy/fan-120242634.webp?inline') },
  '132789902': { id: 'fan-132789902', title: "ドロシー", credit: "nigi", source: 'https://www.pixiv.net/artworks/132789902', w: '265px', pos: '50% 2%', load: () => import('./dorothy/fan-132789902.webp?inline') },
  '114751346': { id: 'fan-114751346', title: "ドロシー(ニケ)", credit: "DisgustingTokki", source: 'https://www.pixiv.net/artworks/114751346', w: '265px', pos: '50% 22%', load: () => import('./dorothy/fan-114751346.webp?inline') },
  '108461258': { id: 'fan-108461258', title: "GODDESS", credit: "御堂ペンギン@土曜ア-71ab", source: 'https://www.pixiv.net/artworks/108461258', w: '275px', pos: '50% 8%', load: () => import('./dorothy/fan-108461258.webp?inline') },
}
const nav = [
  { title: '运行总览', icon: DataLine, art: artworks['135842873'] },
  { title: '机器管理', icon: Monitor, art: artworks['108659676'] },
  { title: '线路与落地', icon: Connection, art: artworks['107750524'] },
  { title: '节点合集', icon: Collection, art: artworks['140233961'] },
  { title: '生成二维码', icon: Grid, art: artworks['138462136'] },
  { title: '订阅用户', icon: User, art: artworks['139891756'] },
  { title: '配置模板', icon: Document, art: artworks['123029238'] },
  { title: '证书中心', icon: Tickets, art: artworks['114021041'] },
  { title: '通知渠道', icon: Message, art: artworks['125671331'] },
  { title: '流量与事件', icon: DataLine, art: artworks['116448817'] },
  { title: '任务与订阅设置', icon: Timer, art: artworks['114734026'] },
  { title: '规则与 GeoData', icon: Document, art: artworks['105888696'] },
  { title: '通知计划', icon: Timer, art: artworks['120242634'] },
  { title: '网络集成', icon: Connection, art: artworks['132789902'] },
  { title: '设置', icon: SetUp, art: artworks['114751346'] },
]
const lockArtwork = artworks['108461258']
const artwork = computed(() => unlocked.value
  ? nav.find(item => item.title === section.value)?.art ?? lockArtwork
  : lockArtwork)
const displayedArt = ref<{ src: string, info: (typeof artworks)[keyof typeof artworks] }>()
watch(artwork, async (info, _, onCleanup) => {
  let current = true
  onCleanup(() => { current = false })
  try {
    const { default: src } = await info.load()
    if (current) displayedArt.value = { src, info }
  } catch {
    if (current) displayedArt.value = undefined
  }
}, { immediate: true })
const rows = computed(() =>
  machines.value.flatMap((m) =>
    m.nodes.filter((n) => !n.internalExit).map((n) => ({ ...n, machine: m.name })),
  ),
)
const selections = ref<string[]>([]),
  logs = ref(''),
  logOpen = ref(false)
async function confirmed(text: string) {
  try {
    await ElMessageBox.confirm(text, '确认操作', {
      confirmButtonText: '继续',
      cancelButtonText: '取消',
    })
    return true
  } catch {
    return false
  }
}
function fileDownload(content: BlobPart, name: string, type = 'application/octet-stream') {
  const url = URL.createObjectURL(new Blob([content], { type }))
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
function exportGroup() {
  return task(async () =>
    fileDownload(
      await api<string>('collection', { nodes: selections.value }),
      '节点合集.yaml',
    ),
  )
}
function backup() {
  return task(async () => {
    const b = atob(await api<string>('backup'))
    fileDownload(
      Uint8Array.from(b, (c) => c.charCodeAt(0)),
      'inventory.enc',
    )
  })
}
type ImportSummary = {
  machines: number
  nodes: number
  sshKeys: number
  missingKeys: number
}
const exportForm = reactive({ includeKeys: true, password: '' })
const importOpen = ref(false)
const importInput = ref<HTMLInputElement>()
const importForm = reactive({
  fileName: '',
  bundle: '',
  password: '',
  newMaster: '',
  mode: 'merge' as 'merge' | 'replace',
})
function clearImport() {
  importForm.fileName = ''
  importForm.bundle = ''
  importForm.password = ''
  importForm.newMaster = ''
  importForm.mode = 'merge'
  if (importInput.value) importInput.value.value = ''
}
function openImport() {
  clearImport()
  if (!unlocked.value) importForm.mode = 'replace'
  importOpen.value = true
}
async function pickImportFile(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  if (!file) return
  if (file.size > 3 * 1024 * 1024) {
    failed.value = true
    message.value = tr('迁移包文件不能超过 3 MB')
    return
  }
  const bytes = new Uint8Array(await file.arrayBuffer())
  let binary = ''
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  }
  importForm.fileName = file.name
  importForm.bundle = btoa(binary)
}
function exportBundle() {
  return task(async () => {
    const b64 = await api<string>('bundle-export', {
      includeKeys: exportForm.includeKeys,
      password: exportForm.password,
    })
    exportForm.password = ''
    const raw = atob(b64)
    const stamp = new Date().toISOString().slice(0, 10)
    fileDownload(
      Uint8Array.from(raw, (c) => c.charCodeAt(0)),
      `vps-migration-${stamp}.vpspack`,
    )
    message.value = tr('跨机迁移包已加密导出')
  })
}
async function submitImport() {
  if (!importForm.bundle || !importForm.password) return
  if (
    unlocked.value &&
    importForm.mode === 'replace' &&
    !(await confirmed(tr('完整覆盖将替换当前资料库中的全部记录，是否继续？')))
  )
    return
  return task(async () => {
    const res = unlocked.value
      ? await api<ImportSummary>('bundle-import', {
          bundle: importForm.bundle,
          password: importForm.password,
          mode: importForm.mode,
        })
      : await api<ImportSummary>('restore-new', {
          bundle: importForm.bundle,
          password: importForm.password,
          newMaster: importForm.newMaster,
        })
    importOpen.value = false
    clearImport()
    exists.value = true
    unlocked.value = true
    await refresh()
    let summary = `${tr('已导入')} ${res.machines} ${tr('台 VPS ·')} ${res.nodes} ${tr('个节点')}`
    if (res.sshKeys) summary += ` · ${res.sshKeys} ${tr('份 SSH 私钥已自动配置')}`
    if (res.missingKeys) summary += `（${res.missingKeys} ${tr('台机器需手动指定本机私钥路径')}）`
    message.value = summary
  })
}
async function manage(n: NodeRecord, operation: string) {
  if (operation === 'up') {
    const m = machine.value
    if (!m) return
    const ids = m.nodes.map((x) => x.id),
      i = ids.indexOf(n.id)
    if (i < 1) return
    ;[ids[i], ids[i - 1]] = [ids[i - 1], ids[i]]
    return task(async () => {
      await api('node-order', { id: m.id, ids })
      await refresh()
    })
  }
  if (operation === 'discard') {
    if (await confirmed('丢弃这条本地草稿？'))
      return task(async () => {
        await api('discard-draft', { id: selected.value, nodeId: n.id })
        await refresh()
      })
    return
  }
  if (operation === 'detail') {
    inspectNode.value = n
    inspectOpen.value = true
    return
  }
  const labels: Record<string, string> = {
    restart: '重启',
    start: '启动',
    stop: '停止',
    enable: '开机启用',
    disable: '开机停用',
    uninstall: '卸载',
  }
  if (
    labels[operation] &&
    !(await confirmed(
      `${labels[operation]} ${machine.value?.name} 上的 ${n.name}？`,
    ))
  )
    return
  return task(async () => {
    const result = await api<string>('service', {
      id: selected.value,
      nodeId: n.id,
      operation,
    })
    if (operation === 'share') {
      await showQr(result, n.name)
    } else if (operation === 'test-proxy') {
      message.value = result
    } else if (operation === 'logs') {
      logs.value = result || '暂无日志'
      logOpen.value = true
    } else {
      await refresh()
      message.value = '实例状态已更新'
    }
  })
}
async function api<T = unknown>(action: string, data: object = {}): Promise<T> {
  const response = await fetch('/api/' + action, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
  const payload = await response.json()
  if (!response.ok) {
    if (response.status === 401) {
      unlocked.value = false
      machines.value = []
      Object.assign(form, initial())
    }
    throw new Error(payload.error || '操作失败')
  }
  return payload.result
}
async function applySshSettings(id: string, data: object) {
  await task(async () => {
    try {
      const state = await api<string>('ssh-settings', { id, ...data })
      message.value = state === 'committed' ? 'SSH 设置已验证并保存' : '已核对，使用原 SSH 设置'
    } finally {
      await refresh()
    }
  })
}
async function refresh() {
  machines.value = await api<Machine[]>('list')
  if (!machine.value) selected.value = machines.value[0]?.id || ''
}
async function task(fn: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  message.value = ''
  failed.value = false
  try {
    await fn()
  } catch (e) {
    failed.value = true
    message.value = e instanceof Error ? e.message : '操作失败'
  } finally {
    busy.value = false
  }
}
onMounted(() =>
  task(async () => {
    const status = await (await fetch('/api/status')).json()
    sharePort.value = status.sharePort || 8766
    exists.value = status.exists
    unlocked.value = status.authenticated
    if (unlocked.value) await refresh()
    ready.value = true
  }),
)
function unlock() {
  return task(async () => {
    await api('unlock', { password: master.value })
    master.value = ''
    exists.value = true
    unlocked.value = true
    await refresh()
  })
}
function lock() {
  return task(async () => {
    await api('lock')
    logs.value = ''
    logOpen.value = false
    selections.value = []
    section.value = '机器管理'
    unlocked.value = false
    machines.value = []
    editing.value = false
    importOpen.value = false
    exportForm.password = ''
    clearImport()
    candidate.value = ''
    Object.assign(form, initial())
  })
}
function choose(id: string) {
  selected.value = id
  editing.value = false
  candidate.value = ''
  message.value = ''
  Object.assign(form, initial())
}
function edit(current?: Machine) {
  Object.assign(form, initial())
  pasteKeyOpen.value = false
  if (current)
    for (const key of [
      'id',
      'name',
      'host',
      'port',
      'user',
      'auth',
      'keyfile',
      'region',
      'tags',
      'expires',
      'quotaGB',
    ] as const)
      Object.assign(form, { [key]: current[key] })
  editing.value = true
  candidate.value = ''
  message.value = ''
}
async function pickSshKeyFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (file.size > 32 * 1024) {
    failed.value = true
    message.value = tr('SSH 私钥体积不能超过 32 KB')
    return
  }
  const text = (await file.text()).replace(/\r\n/g, '\n').trim()
  if (!text) {
    failed.value = true
    message.value = tr('所选私钥文件内容为空')
    return
  }
  failed.value = false
  message.value = ''
  form.privateKey = text + '\n'
  form.keyName = file.name
}
function save() {
  return task(async () => {
    const newId = await api<string>('save', form)
    await refresh()
    choose(newId)
    message.value = '连接记录已保存'
  })
}
async function remove() {
  if (
    !(await confirmed(
      '从本机删除这台 VPS 的 SSH 记录和节点导出资料？远端服务会继续运行。',
    ))
  )
    return
  return task(async () => {
    await api('delete', { id: selected.value })
    await refresh()
    choose(selected.value)
    message.value = '已删除本地记录'
  })
}
async function orderMachine() {
  const ids = machines.value.map((m) => m.id),
    pos = ids.indexOf(selected.value)
  if (pos <= 0) return
  ;[ids[pos], ids[pos - 1]] = [ids[pos - 1], ids[pos]]
  return task(async () => {
    await api('machine-order', { ids })
    await refresh()
  })
}
async function resetMachine() {
  if (!(await confirmed('将这台 VPS 的套餐用量从当前采样重新计数？'))) return
  return task(async () => {
    await api('machine-reset', { id: selected.value })
    message.value = '机器用量已归零'
  })
}
function draft() {
  return task(async () => {
    logs.value = await api<string>('draft', {
      id: selected.value,
      nodePort: nodePort.value,
      protocol: protocol.value,
      sni: sni.value,
    })
    logOpen.value = true
    await refresh()
  })
}
function fingerprint() {
  return task(async () => {
    candidate.value = await api<string>('probe', { id: selected.value })
  })
}
function trust() {
  return task(async () => {
    await api('trust', { id: selected.value, fingerprint: candidate.value })
    candidate.value = ''
    await refresh()
    message.value = '已保存主机指纹'
  })
}
function test() {
  return task(async () => {
    message.value =
      'SSH 登录成功 · ' +
      (await api<string>('test', { id: selected.value }))
        .split('\n')
        .join(' · ')
  })
}
async function deploy(node?: NodeRecord) {
  const m = machine.value
  if (
    !m ||
    !(await confirmed(
      `在 ${m.name}（${m.host}）部署 ${label(node?.protocol || protocol.value)}，端口 ${node?.port || nodePort.value}？`,
    ))
  )
    return
  return task(async () => {
    message.value = '正在连接 VPS、校验内核并启动服务…'
    try {
      await api(node ? 'retry' : 'deploy', {
        id: m.id,
        nodeId: node?.id,
        protocol: protocol.value,
        nodePort: nodePort.value,
        sni: sni.value,
      })
      message.value = '服务已启动，远端已监听指定端口'
    } finally {
      await refresh()
    }
  })
}
function download() {
  return task(async () => {
    const content = await api<string>('export', { id: selected.value })
    const url = URL.createObjectURL(
      new Blob([content], { type: 'application/yaml' }),
    )
    const a = document.createElement('a')
    a.href = url
    a.download = (machine.value?.name || 'nodes') + '.yaml'
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  })
}
async function showQr(uri: string, name: string) {
  const png = await QRCode.toDataURL(uri, { width: 720, margin: 4, errorCorrectionLevel: 'M' })
  codeName.value = name
  codeText.value = uri
  codeImage.value = png
  codeOpen.value = true
}
function downloadQr() {
  const bytes = Uint8Array.from(atob(codeImage.value.split(',')[1]), (c) => c.charCodeAt(0))
  const name = codeName.value.replace(/[\\/:*?"<>|]/g, '_')
  fileDownload(bytes, name + '-Shadowrocket.png', 'image/png')
}
function clearCode() {
  codeName.value = ''
  codeImage.value = ''
  codeText.value = ''
}
</script>

<template>
  <el-config-provider :locale="language === 'en' ? en : zh"
    ><div
      class="shell"
      :data-guide="displayedArt?.info.id"
      :style="{
        '--guide-image': displayedArt ? `url(${displayedArt.src})` : 'none',
        '--art-w': displayedArt?.info.w || '270px',
        '--art-pos': displayedArt?.info.pos || '50% 15%',
        '--welcome-image': `url(${welcomeCutout})`,
      }"
    >
      <aside class="rail">
        <div class="brand">
          <span class="brand-emblem" aria-hidden="true">
            <svg viewBox="0 0 36 36" fill="none">
              <path d="M18 3L22.2 12.2L32 14.5L24.2 21L26.4 31L18 25.8L9.6 31L11.8 21L4 14.5L13.8 12.2L18 3Z" fill="url(#doro-wing)" opacity="0.24"/>
              <path d="M6 17C10.5 11.5 14.2 10.5 18 14C21.8 10.5 25.5 11.5 30 17C25.8 17.6 22.6 19.6 18 24.5C13.4 19.6 10.2 17.6 6 17Z" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>
              <path d="M18 7.5L22.6 18L18 28.5L13.4 18L18 7.5Z" fill="url(#doro-gem)" stroke="#fff" stroke-width="1.2"/>
              <defs>
                <linearGradient id="doro-gem" x1="13" y1="8" x2="23" y2="28" gradientUnits="userSpaceOnUse">
                  <stop stop-color="#ff9ec7"/>
                  <stop offset="0.52" stop-color="#d94f8c"/>
                  <stop offset="1" stop-color="#8b5cf6"/>
                </linearGradient>
                <linearGradient id="doro-wing" x1="4" y1="3" x2="32" y2="31" gradientUnits="userSpaceOnUse">
                  <stop stop-color="#f5c97b"/>
                  <stop offset="1" stop-color="#c084fc"/>
                </linearGradient>
              </defs>
            </svg>
          </span>
          <div class="brand-copy">
            <span>{{ tr('VPS 管理台') }}</span>
            <small class="brand-sub">EDEN · DOROTHY</small>
          </div>
        </div>
        <el-menu
          v-if="unlocked"
          :default-active="section"
          @select="section = $event"
          ><el-menu-item
            v-for="item in nav"
            :key="item.title"
            :index="item.title"
            :disabled="busy"
            ><el-icon><component :is="item.icon" /></el-icon
            >{{ tr(item.title) }}</el-menu-item
          ></el-menu
        >
        <div class="rail-companion" aria-hidden="true">
          <img :src="companionCutout" alt="" />
          <span>✦ PARADISE ARCHIVE ✦</span>
        </div>
        <div class="rail-bottom">
          <span class="dot"></span>{{ tr('本地工作区') }}
        </div>
      </aside>
      <div class="workspace">
        <header>
          <span>{{ tr(unlocked ? section : '本地资料库') }}</span>
          <a v-if="displayedArt" class="art-credit" :href="displayedArt.info.source"
            target="_blank" rel="noopener noreferrer" :title="displayedArt.info.title">
            {{ displayedArt.info.title }} · {{ displayedArt.info.credit }} ↗
          </a>
          <div class="actions">
            <el-button @click="language = language === 'en' ? 'zh' : 'en'">{{
              language === 'en' ? '中文' : 'English'
            }}</el-button>
            <el-button
              v-if="unlocked"
              :icon="Lock"
              :disabled="busy"
              @click="lock"
              >{{ tr('锁定') }}</el-button
            >
          </div>
        </header>
        <main>
          <el-alert
            v-if="message"
            :type="failed ? 'error' : 'success'"
            :title="message"
            show-icon
            :closable="false"
            role="status"
          />
          <section v-if="ready && !unlocked" class="unlock panel">
            <div class="unlock-stage" aria-hidden="true">
              <div class="unlock-portrait"></div>
              <div class="unlock-badge">✦ OVER ZONE // EDEN ARCHIVE ✦</div>
            </div>
            <div class="unlock-body">
              <span class="unlock-eyebrow">INHERIT SQUAD · ENCRYPTED VAULT</span>
              <el-icon class="lock-symbol"><Key /></el-icon>
              <h1>{{ tr(exists ? '解锁管理台' : '创建本地资料库') }}</h1>
              <p>
                {{
                  tr(
                    exists
                      ? '输入主密码，访问本机保存的 SSH 连接和节点。'
                      : '设置主密码，用于加密 SSH 凭据和节点资料。',
                  )
                }}
              </p>
              <el-form label-position="top" @submit.prevent="unlock"
                ><el-form-item :label="tr('主密码')"
                  ><el-input
                    v-model="master"
                    type="password"
                    show-password
                    :autocomplete="exists ? 'current-password' : 'new-password'"
                    required /></el-form-item
                ><el-button class="unlock-submit" type="primary" native-type="submit" :loading="busy">{{
                  tr(exists ? '解锁' : '创建资料库')
                }}</el-button
                ><el-button
                  v-if="!exists"
                  class="unlock-restore"
                  :icon="Upload"
                  :disabled="busy"
                  @click="openImport"
                  >{{ tr('从迁移包直接恢复 (.vpspack / .enc)') }}</el-button
                ></el-form
              >
            </div>
          </section>
          <template v-if="unlocked">
            <template v-if="section === '机器管理'">
              <div class="heading">
                <div>
                  <h1>{{ tr('机器管理') }}</h1>
                  <p>
                    {{ machines.length }}{{ tr('台 VPS ·') }}{{ rows.length
                    }}{{ tr('个节点') }}
                  </p>
                </div>
                <el-button
                  type="primary"
                  :icon="Plus"
                  :disabled="busy"
                  @click="edit()"
                  >{{ tr('新增 VPS') }}</el-button
                >
              </div>
              <div class="columns">
                <section class="panel inventory">
                  <h2>{{ tr('SSH 连接') }}</h2>
                  <el-empty
                    v-if="!machines.length"
                    :description="tr('暂无连接')"
                    :image-size="54"
                  />
                  <button
                    v-for="m in machines"
                    :key="m.id"
                    class="machine"
                    :class="{ chosen: selected === m.id }"
                    :disabled="busy"
                    @click="choose(m.id)"
                  >
                    <el-icon><Monitor /></el-icon
                    ><span
                      ><b>{{ m.name }}</b
                      ><small>{{ m.host }} · {{ m.port }}</small></span
                    >
                  </button>
                </section>
                <section v-if="machine" class="panel detail">
                  <div class="heading">
                    <div>
                      <h2>{{ machine.name }}</h2>
                      <p class="mono">
                        {{ machine.user }}@{{ machine.host }} ·
                        {{ machine.port }}
                      </p>
                    </div>
                    <div class="actions">
                      <el-button :disabled="busy" @click="edit(machine)">{{
                        tr('编辑')
                      }}</el-button><el-button
                        :disabled="busy || machines[0]?.id === selected"
                        @click="orderMachine"
                        >{{ tr('上移') }}</el-button
                      ><el-button :disabled="busy" @click="resetMachine">{{
                        tr('用量归零')
                      }}</el-button
                      ><el-button
                        type="danger"
                        plain
                        :disabled="busy"
                        @click="remove"
                        >{{ tr('删除') }}</el-button
                      >
                    </div>
                  </div>
                  <el-tabs>
                    <el-tab-pane :label="tr('节点实例')"
                      ><div class="subhead">
                        <h3>{{ tr('部署记录') }}</h3>
                        <el-button
                          :disabled="
                            busy ||
                            !machine.nodes.some((n) => n.status === '运行中')
                          "
                          :icon="Download"
                          @click="download"
                          >{{ tr('单机 YAML') }}</el-button
                        >
                      </div>
                      <el-table
                        :data="machine.nodes"
                        :empty-text="tr('尚无部署记录')"
                        ><el-table-column
                          :label="tr('协议 / 端口')"
                          min-width="160"
                          ><template #default="{ row }"
                            ><b>{{ label(row.protocol) }}</b
                            ><small>{{ row.port }}</small></template
                          ></el-table-column
                        ><el-table-column
                          :label="tr('最近状态')"
                          min-width="110"
                          ><template #default="{ row }"
                            ><el-tag
                              :type="
                                row.status === '运行中' ? 'success' : 'info'
                              "
                              >{{ tr(row.status) }}</el-tag
                            ><small v-if="row.checked">{{
                              new Date(row.checked).toLocaleString()
                            }}</small></template
                          ></el-table-column
                        >
                        <el-table-column :label="tr('操作')" min-width="140"
                          ><template #default="{ row }"
                            ><el-button
                              link
                              type="primary"
                              :disabled="busy"
                              @click="manage(row, 'inspect')"
                              >{{ tr('刷新') }}</el-button
                            ><el-dropdown
                              trigger="click"
                              :disabled="busy"
                              @command="
                                (cmd: string) =>
                                  cmd === 'retry'
                                    ? deploy(row)
                                    : manage(row, cmd)
                              "
                              ><el-button link>{{ tr('管理 ▾') }}</el-button
                              ><template #dropdown
                                ><el-dropdown-menu
                                  ><el-dropdown-item
                                    v-for="[k, v] in [
                                      ['detail', '配置与内核'],
                                      ['up', '上移'],
                                      ['test-proxy', '检测实际出口'],
                                      ['share', '分享二维码'],
                                      ['logs', '日志'],
                                      ['start', '启动'],
                                      ['stop', '停止'],
                                      ['restart', '重启'],
                                      ['enable', '开机启用'],
                                      ['disable', '开机停用'],
                                      ['uninstall', '卸载'],
                                    ]"
                                    :key="k"
                                    :command="k"
                                    >{{ tr(v) }}</el-dropdown-item
                                  ><el-dropdown-item
                                    v-if="row.status === '待部署'"
                                    command="discard"
                                    >{{ tr('丢弃草稿') }}</el-dropdown-item
                                  ><el-dropdown-item
                                    v-if="
                                      ['待复核', '待部署'].includes(row.status)
                                    "
                                    command="retry"
                                    >{{ tr('重试部署') }}</el-dropdown-item
                                  ></el-dropdown-menu
                                ></template
                              ></el-dropdown
                            ></template
                          ></el-table-column
                        ></el-table
                      >
                      <h3 class="form-heading">{{ tr('部署新节点') }}</h3>
                      <el-form
                        label-position="top"
                        :disabled="busy || !machine.pin"
                        @submit.prevent="deploy()"
                        ><div class="pair">
                          <el-form-item :label="tr('协议')"
                            ><el-select
                              v-model="protocol"
                              :aria-label="tr('协议')"
                              ><el-option
                                v-for="(v, k) in protocols"
                                :key="k"
                                :label="v"
                                :value="k" /></el-select></el-form-item
                          ><el-form-item :label="tr('端口')"
                            ><el-input-number
                              v-model="nodePort"
                              :min="1"
                              :max="65535"
                              controls-position="right"
                          /></el-form-item>
                        </div>
                        <el-form-item
                          v-if="['vless', 'shadowquic'].includes(protocol)"
                          :label="tr('握手域名')"
                          ><el-input v-model="sni" /></el-form-item
                        ><el-button type="primary" native-type="submit">{{
                          tr('部署到这台 VPS')
                        }}</el-button
                        ><el-button @click="draft">{{
                          tr('保存并预览草稿')
                        }}</el-button></el-form
                      >
                      <p v-if="!machine.pin">
                        {{ tr('首次部署前，请在「SSH 认证」中核对主机指纹。') }}
                      </p>
                    </el-tab-pane>
                    <el-tab-pane :label="tr('同步授权')"
                      ><p>
                        {{
                          tr(
                            '将用户授权、证书和服务端模板同步到这台机器的运行中实例。配置变更会重启对应服务。',
                          )
                        }}
                      </p>
                      <el-button
                        :disabled="busy || !machine.pin"
                        @click="
                          task(async () => {
                            await api('sync', { id: selected })
                            await refresh()
                            message = '授权已同步'
                          })
                        "
                        >{{ tr('同步这台机器') }}</el-button
                      ></el-tab-pane
                    ><el-tab-pane :label="tr('SSH 认证')"
                      ><p>
                        {{
                          machine.auth === 'key'
                            ? machine.hasPrivateKey
                              ? `${tr('私钥认证（已加密内嵌于资料库')}${machine.keyName ? ` · ${machine.keyName}` : ''}）`
                              : tr('本机私钥认证')
                            : tr('密码认证')
                        }}
                      </p>
                      <code>{{
                        candidate || machine.pin || '尚未核对指纹'
                      }}</code>
                      <p v-if="candidate">
                        {{ tr('请与服务商控制台显示的 SSH 主机指纹核对。') }}
                      </p>
                      <div class="actions">
                        <el-button :disabled="busy" @click="fingerprint">{{
                          tr('获取主机指纹')
                        }}</el-button><el-button
                          v-if="candidate"
                          :disabled="busy"
                          @click="trust"
                          >{{ tr('指纹一致，保存') }}</el-button
                        ><el-button
                          :disabled="busy || !machine.pin"
                          @click="test"
                          >{{ tr('测试 SSH 登录') }}</el-button
                        >
                      </div>
                      <SshSettings :key="machine.id" :machine="machine" :busy="busy" :apply="applySshSettings" />
                    </el-tab-pane>
                  </el-tabs>
                </section>
                <section v-else class="panel">
                  <el-empty :description="tr('添加一台 VPS，开始管理节点')"
                    ><el-button type="primary" @click="edit()">{{
                      tr('添加连接')
                    }}</el-button></el-empty
                  >
                </section>
              </div>
            </template>
            <template v-if="section === '节点合集'"
              ><div class="heading">
                <h1>{{ tr('节点合集') }}</h1>
                <el-button
                  type="primary"
                  :disabled="busy || !selections.length"
                  :icon="Download"
                  @click="exportGroup"
                  >{{ tr('导出所选 YAML') }}</el-button
                >
              </div>
              <div class="actions spaced">
                <el-input
                  v-model="batchVersion"
                  style="max-width: 225px"
                  :placeholder="tr('内核版本（默认最新）')"
                /><el-button
                  :disabled="busy || !selections.length"
                  @click="batchUpgrade"
                  >{{ tr('批量升级') }}</el-button
                >
              </div>
              <pre v-if="batchReport">{{ batchReport }}</pre>
              <section class="panel">
                <el-table
                  :data="rows"
                  row-key="id"
                  @selection-change="
                    (items: NodeRecord[]) =>
                      (selections = items.map((n) => n.id))
                  "
                  ><el-table-column
                    type="selection"
                    :selectable="
                      (n: NodeRecord) => n.status === '运行中'
                    " /><el-table-column
                    prop="name"
                    :label="tr('节点')"
                    min-width="160" /><el-table-column
                    prop="machine"
                    label="VPS" /><el-table-column
                    prop="port"
                    :label="tr('端口')" /><el-table-column
                    prop="status"
                    :label="tr('状态')"
                /></el-table></section
            ></template>
            <QrGenerator v-if="section === '生成二维码'"
              :machines="machines" :busy="busy" :api="api" :task="task" :show-qr="showQr"
            />
            <Chains :show-qr="showQr" v-if="section === '线路与落地'" :machines="machines" :api="api" :busy="busy" :task="task" :refresh="refresh" />
            <Overview
              v-if="section === '运行总览'"
              :machines="machines"
              :api="api"
            /><ControlCenter
              v-if="
                !['运行总览', '机器管理', '节点合集', '线路与落地', '生成二维码', '设置'].includes(section)
              "
              :page="section"
              :machines="machines"
              :api="api"
              :share-port="sharePort"
            />
            <template v-if="section === '设置'"
              ><div class="heading">
                <h1>{{ tr('工作区设置') }}</h1>
              </div>
              <section class="panel settings">
                <h2>{{ tr('跨机迁移与加密备份') }}</h2>
                <p>
                  {{
                    tr(
                      '导出加密迁移包（.vpspack），包含 VPS 清单、节点配置、证书及可选的 SSH 私钥文件，可在另一台电脑直接导入恢复。',
                    )
                  }}
                </p>
                <el-form label-position="top" @submit.prevent="exportBundle">
                  <el-checkbox v-model="exportForm.includeKeys">{{
                    tr('一并打包本机引用的 SSH 私钥文件（跨电脑自动恢复路径与权限）')
                  }}</el-checkbox>
                  <el-form-item
                    class="spaced"
                    :label="tr('独立迁移密码（可选，留空则使用当前主密码加密）')"
                  >
                    <el-input
                      v-model="exportForm.password"
                      type="password"
                      show-password
                      autocomplete="new-password"
                      :placeholder="tr('留空使用当前主密码')"
                    />
                  </el-form-item>
                  <div class="actions">
                    <el-button
                      type="primary"
                      native-type="submit"
                      :icon="Download"
                      :disabled="busy"
                      >{{ tr('导出跨机迁移包 (.vpspack)') }}</el-button
                    >
                    <el-button
                      :icon="Upload"
                      :disabled="busy"
                      @click="openImport"
                      >{{ tr('导入迁移包 / 备份') }}</el-button
                    >
                    <el-button :disabled="busy" @click="backup">{{
                      tr('下载加密备份')
                    }}</el-button>
                  </div>
                </el-form>
              </section>
              <section class="panel settings">
                <h2>{{ tr('更换主密码') }}</h2>
                <el-form label-position="top" @submit.prevent="rekey"
                  ><el-form-item :label="tr('原主密码')"
                    ><el-input
                      type="password"
                      v-model="credentials.current"
                      required /></el-form-item
                  ><el-form-item :label="tr('新主密码')"
                    ><el-input
                      type="password"
                      v-model="credentials.password"
                      required /></el-form-item
                  ><el-button native-type="submit" :disabled="busy">{{
                    tr('更换主密码')
                  }}</el-button></el-form
                >
              </section>
              <WorkspaceSettings :api="api"
            /></template>
          </template>
        </main>
      </div>
      <el-dialog
        v-model="editing"
        :title="tr(form.id ? '编辑 SSH 连接' : '新增 VPS')"
        width="min(520px,94vw)"
        destroy-on-close
        :close-on-click-modal="false"
        @closed="Object.assign(form, initial())"
        ><el-form label-position="top" :disabled="busy" @submit.prevent="save">
          <el-form-item :label="tr('机器名称')"
            ><el-input v-model="form.name" required maxlength="80"
          /></el-form-item>
          <div class="pair">
            <el-form-item :label="tr('IP 或域名')"
              ><el-input v-model="form.host" required /></el-form-item
            ><el-form-item :label="tr('SSH 端口')"
              ><el-input-number
                v-model="form.port"
                :min="1"
                :max="65535"
                controls-position="right"
            /></el-form-item>
          </div>
          <div class="pair">
            <el-form-item :label="tr('SSH 用户')"
              ><el-input v-model="form.user" required /></el-form-item
            ><el-form-item :label="tr('认证方式')"
              ><el-select v-model="form.auth"
                ><el-option value="password" :label="tr('密码')" /><el-option
                  value="key"
                  :label="tr('私钥')" /></el-select
            ></el-form-item>
          </div>
          <div class="pair">
            <el-form-item :label="tr('地区')"
              ><el-input v-model="form.region" /></el-form-item
            ><el-form-item :label="tr('标签')"
              ><el-select
                v-model="form.tags"
                multiple
                filterable
                allow-create
                default-first-option
            /></el-form-item>
          </div>
          <div class="pair">
            <el-form-item :label="tr('到期时间')"
              ><el-date-picker
                v-model="form.expires"
                value-format="YYYY-MM-DD" /></el-form-item
            ><el-form-item :label="tr('额度（GB，0 为不限）')"
              ><el-input-number v-model="form.quotaGB" :min="0"
            /></el-form-item>
          </div>
          <template v-if="form.auth === 'key'">
            <el-form-item :label="tr('SSH 私钥（加密存入资料库，跨电脑自动装载）')">
              <input
                ref="sshKeyInput"
                type="file"
                style="display: none"
                @change="pickSshKeyFile"
              />
              <div class="actions">
                <el-button :icon="Upload" @click="sshKeyInput?.click()">{{
                  tr('选择私钥文件')
                }}</el-button>
                <el-button
                  link
                  type="primary"
                  @click="pasteKeyOpen = !pasteKeyOpen"
                  >{{ tr(pasteKeyOpen ? '收起粘贴框' : '粘贴私钥文本') }}</el-button
                >
                <el-tag v-if="form.privateKey" type="success"
                  >{{ tr('已载入新私钥')
                  }}{{ form.keyName ? ` · ${form.keyName}` : '' }}</el-tag
                >
                <el-tag v-else-if="editingMachine?.hasPrivateKey" type="success"
                  >{{ tr('资料库已内嵌私钥')
                  }}{{
                    editingMachine.keyName ? ` · ${editingMachine.keyName}` : ''
                  }}</el-tag
                >
                <el-button
                  v-if="form.privateKey"
                  link
                  @click="
                    form.privateKey = '';
                    form.keyName = ''
                  "
                  >{{ tr('清除重选') }}</el-button
                >
              </div>
              <el-input
                v-if="pasteKeyOpen"
                v-model="form.privateKey"
                type="textarea"
                :rows="4"
                style="margin-top: 8px"
                placeholder="-----BEGIN OPENSSH PRIVATE KEY-----"
                @input="
                  () => {
                    if (form.privateKey && !form.keyName) form.keyName = 'pasted_key'
                  }
                "
              />
            </el-form-item>
            <el-form-item :label="tr('本机私钥路径（可选）')"
              ><el-input
                v-model="form.keyfile"
                :placeholder="
                  tr(
                    form.privateKey || editingMachine?.hasPrivateKey
                      ? '已内嵌私钥到资料库，此处可留空'
                      : '已选文件可留空；或填 ~/.ssh/id_ed25519 自动读取并内嵌',
                  )
                "
            /></el-form-item>
          </template><el-form-item
            :label="tr(form.auth === 'key' ? '私钥口令（可选）' : 'SSH 密码')"
            ><el-input
              v-model="form.secret"
              type="password"
              show-password
              autocomplete="new-password"
              :placeholder="form.id ? '留空沿用现有凭据' : ''"
          /></el-form-item>
          <el-alert
            v-if="failed && message"
            type="error"
            :title="message"
            :closable="false"
          />
          <div class="actions">
            <el-button @click="editing = false">{{
              tr('取消')
            }}</el-button><el-button type="primary" native-type="submit">{{
              tr('保存连接')
            }}</el-button>
          </div></el-form
        ></el-dialog
      >
      <el-dialog
        v-model="inspectOpen"
        :title="tr('实例管理')"
        destroy-on-close
        width="min(640px,95vw)"
        ><InstanceDialog
          v-if="machine && inspectNode"
          :node="inspectNode"
          :machine="machine"
          :machines="machines"
          :api="api"
          @done="refresh"
      /></el-dialog>
      <el-dialog
        v-model="codeOpen"
        :title="tr('分享二维码')"
        width="min(430px,94vw)"
        @closed="clearCode"
      >
        <p>{{ codeName }}</p>
        <img v-if="codeImage" :src="codeImage" :alt="tr('节点二维码')" style="display:block;width:min(100%,340px);height:auto;margin:0 auto 12px" />
        <el-input :model-value="codeText" readonly />
        <template #footer>
          <el-button type="primary" :disabled="!codeImage" @click="downloadQr">{{ tr('下载二维码 PNG') }}</el-button>
        </template>
      </el-dialog>
      <el-dialog
        v-model="importOpen"
        :title="tr('导入跨机迁移包')"
        width="min(500px,94vw)"
        destroy-on-close
        @closed="clearImport"
      >
        <el-form label-position="top" :disabled="busy" @submit.prevent="submitImport">
          <el-form-item :label="tr('选择文件（支持 .vpspack 与 inventory.enc）')">
            <input
              ref="importInput"
              type="file"
              accept=".vpspack,.enc"
              style="display: none"
              @change="pickImportFile"
            />
            <div class="actions">
              <el-button :icon="Upload" @click="importInput?.click()">{{
                tr('选择迁移包文件')
              }}</el-button>
              <span v-if="importForm.fileName" class="mono">{{
                importForm.fileName
              }}</span>
            </div>
          </el-form-item>
          <el-form-item :label="tr('迁移包解密密码')">
            <el-input
              v-model="importForm.password"
              type="password"
              show-password
              autocomplete="off"
              :placeholder="tr('输入导出该文件时使用的密码')"
              required
            />
          </el-form-item>
          <el-form-item v-if="unlocked" :label="tr('导入方式')">
            <el-radio-group v-model="importForm.mode">
              <el-radio-button value="merge">{{
                tr('合并导入（保留本机记录）')
              }}</el-radio-button>
              <el-radio-button value="replace">{{
                tr('完整覆盖')
              }}</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item
            v-else
            :label="tr('设置本机主密码（可选，留空则沿用迁移包密码）')"
          >
            <el-input
              v-model="importForm.newMaster"
              type="password"
              show-password
              autocomplete="new-password"
              :placeholder="tr('留空则直接作为本机主密码')"
            />
          </el-form-item>
          <div class="actions">
            <el-button @click="importOpen = false">{{ tr('取消') }}</el-button>
            <el-button
              type="primary"
              native-type="submit"
              :loading="busy"
              :disabled="!importForm.bundle || !importForm.password"
              >{{ tr('解密并导入') }}</el-button
            >
          </div>
        </el-form>
      </el-dialog>
      <el-dialog
        v-model="logOpen"
        :title="tr('操作详情')"
        width="min(790px,94vw)"
      >
        <pre>{{ logs }}</pre>
      </el-dialog>
    </div></el-config-provider
  >
</template>
