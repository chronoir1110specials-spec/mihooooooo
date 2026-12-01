<script setup lang="ts">
import { tr } from './locale'
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
type Item = Record<string, any>
const p = defineProps<{
  machine: Item
  node: Item
  machines: Item[]
  api: <T = unknown>(action: string, data?: object) => Promise<T>
}>()
const emit = defineEmits<{ done: [] }>()
const form = ref({
  owner: p.node.owner || '',
  extraServer: p.node.extraServer || '',
  extraClient: p.node.extraClient || '',
  endpointText: p.node.endpointText || '',
  endpointURL: p.node.endpointURL || '',
  name: p.node.name,
  port: p.node.port,
  certificate: p.node.certificate || '',
  serverTemplate: p.node.serverTemplate || '',
  exitNode: p.node.exitNode || '',
})
const catalog = ref<{ users: Item[]; certs: Item[]; templates: Item[] }>({
    users: [],
    certs: [],
    templates: [],
  }),
  preview = ref(''),
  result = ref(''),
  failed = ref(false),
  busy = ref(false),
  version = ref('')
const options = computed(() =>
  p.machines.flatMap((m) =>
    m.nodes
      .filter((n: Item) => n.id !== p.node.id && n.status === '运行中')
      .map((n: Item) => ({ ...n, machine: m.name })),
  ),
)
const templates = computed(() =>
  catalog.value.templates.filter((t) => t.kind === 'server'),
)
const id = { id: p.machine.id, nodeId: p.node.id }
async function act(fn: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  failed.value = false
  result.value = ''
  try {
    await fn()
  } catch (e) {
    failed.value = true
    result.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
onMounted(() =>
  act(async () => {
    catalog.value = await p.api('catalog')
  }),
)
function checkEndpoints() {
  return act(async () => {
    result.value = JSON.stringify(
      await p.api('endpoint-test', {
        manual: form.value.endpointText,
        url: form.value.endpointURL,
        port: form.value.port,
      }),
    )
  })
}
async function apply() {
  try {
    await ElMessageBox.confirm('校验配置后将重启选中的节点。', '应用实例配置')
  } catch {
    return
  }
  return act(async () => {
    await p.api('edit-instance', { ...id, ...form.value })
    emit('done')
    result.value = '配置已应用'
  })
}
async function core(op: string) {
  try {
    await ElMessageBox.confirm('此操作会重启选中的节点。', '变更内核')
  } catch {
    return
  }
  return act(async () => {
    result.value = await p.api<string>('service', {
      ...id,
      operation: op,
      version: version.value,
    })
    emit('done')
  })
}
</script>
<template>
  <div>
    <el-alert
      v-if="result"
      :type="failed ? 'error' : 'success'"
      :title="result"
      :closable="false"
    /><el-tabs>
      <el-tab-pane :label="tr('实例配置')"
        ><el-form label-position="top" :disabled="busy" @submit.prevent="apply"
          ><div class="pair">
            <el-form-item :label="tr('节点名称')"
              ><el-input v-model="form.name" required /></el-form-item
            ><el-form-item :label="tr('端口')"
              ><el-input-number v-model="form.port" :min="1" :max="65535"
            /></el-form-item>
          </div>
          <el-form-item
            v-if="['snell', 'sudoku'].includes(node.protocol)"
            :label="tr('独享订阅用户')"
            ><el-select
              v-model="form.owner"
              clearable
              :placeholder="tr('管理员自用')"
              ><el-option
                v-for="u in catalog.users"
                :key="u.id"
                :value="u.id"
                :label="u.name" /></el-select
            ><small>{{
              tr('单密钥协议按实例分配给一位用户。同步后更换该实例的凭据。')
            }}</small></el-form-item
          ><el-form-item :label="tr('指定落地')"
            ><el-select
              v-model="form.exitNode"
              clearable
              :placeholder="tr('直接出口')"
              ><el-option
                v-for="n in options"
                :key="n.id"
                :value="n.id"
                :label="n.machine + ' / ' + n.name" /></el-select></el-form-item
          ><el-form-item :label="tr('服务端模板')"
            ><el-select v-model="form.serverTemplate" clearable
              ><el-option
                v-for="t in templates"
                :key="t.id"
                :value="t.id"
                :label="t.name" /></el-select></el-form-item
          ><el-form-item :label="tr('TLS 证书')"
            ><el-select v-model="form.certificate" clearable
              ><el-option
                v-for="c in catalog.certs"
                :key="c.id"
                :value="c.id"
                :label="c.name" /></el-select></el-form-item
          ><el-collapse
            ><el-collapse-item :title="tr('高级配置与客户端地址')"
              ><el-form-item :label="tr('入站附加 YAML')"
                ><el-input
                  v-model="form.extraServer"
                  type="textarea"
                  :rows="4" /></el-form-item
              ><el-form-item :label="tr('客户端附加 YAML')"
                ><el-input
                  v-model="form.extraClient"
                  type="textarea"
                  :rows="4" /></el-form-item
              ><el-form-item :label="tr('订阅备用地址（每行 host:port#名称）')"
                ><el-input
                  v-model="form.endpointText"
                  type="textarea" /></el-form-item
              ><el-form-item :label="tr('动态地址 API')"
                ><el-input
                  v-model="form.endpointURL"
                  placeholder="https://" /></el-form-item
              ><el-button @click="checkEndpoints()">{{
                tr('测试地址来源')
              }}</el-button></el-collapse-item
            ></el-collapse
          ><el-button class="spaced" type="primary" native-type="submit">{{
            tr('应用配置')
          }}</el-button></el-form
        ></el-tab-pane
      >
      <el-tab-pane :label="tr('配置预览')"
        ><el-button
          :disabled="busy"
          @click="
            act(async () => {
              preview = await api<string>('preview', id)
            })
          "
          >{{ tr('显示已保存配置（含密钥）') }}</el-button
        >
        <pre v-if="preview">{{ preview }}</pre>
      </el-tab-pane>
      <el-tab-pane :label="tr('内核版本')"
        ><p>{{ node.version || node.engine }}</p>
        <el-input
          v-model="version"
          :placeholder="tr('稳定版本标签，留空使用最新稳定版')"
        />
        <div class="actions spaced">
          <el-button type="primary" :disabled="busy" @click="core('upgrade')">{{
            tr('升级')
          }}</el-button><el-button :disabled="busy" @click="core('rollback')">{{
            tr('回退上版')
          }}</el-button>
        </div></el-tab-pane
      >
    </el-tabs>
  </div>
</template>
