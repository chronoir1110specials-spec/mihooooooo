<script setup lang="ts">
import { ref } from 'vue'
import { tr } from './locale'

type Operation = 'password' | 'port' | 'key-only' | 'recover'
const props = defineProps<{
  machine: { id: string; user: string; host: string; port: number; auth: string; pin: string; sshPending: boolean }
  busy: boolean
  apply: (id: string, data: object) => Promise<void>
}>()
const labels = {
  password: '修改账户密码',
  port: '更改 SSH 端口',
  'key-only': '关闭 SSH 密码登录',
  recover: '核对上次变更',
} as const
const operations = ['password', 'port', 'key-only'] as const
const operation = ref<Operation>('port')
const open = ref(false)
const password = ref(''), confirmation = ref(''), keyfile = ref(''), passphrase = ref('')
const port = ref<number>()
const error = ref('')
function clear() {
  password.value = confirmation.value = keyfile.value = passphrase.value = error.value = ''
  port.value = undefined
}
function edit(value: Operation) {
  clear()
  operation.value = value
  open.value = true
}
async function submit() {
  const op = operation.value
  const data: Record<string, unknown> = { operation: op }
  if (op === 'port') {
    if (!port.value || !Number.isInteger(port.value) || port.value < 1 || port.value > 65535 || port.value === props.machine.port) {
      error.value = '请输入不同于当前端口的有效端口'
      return
    }
    data.port = port.value
  } else if (op === 'password') {
    if (!password.value || password.value !== confirmation.value) {
      error.value = '请填写两次相同的新密码'
      return
    }
    data.password = password.value
  } else if (op === 'key-only' && props.machine.auth !== 'key') {
    if (!keyfile.value.trim()) {
      error.value = '请输入本机私钥路径'
      return
    }
    data.keyfile = keyfile.value.trim()
    data.passphrase = passphrase.value
  }
  const id = props.machine.id
  open.value = false
  clear()
  await props.apply(id, data)
}
</script>

<template>
  <el-divider />
  <h3>{{ tr('远端 SSH 设置') }}</h3>
  <p><code>{{ machine.user }}@{{ machine.host }} · {{ machine.port }}/TCP</code></p>
  <div v-if="machine.sshPending">
    <p>{{ tr('上次变更的结果待核对，面板已加密保存新旧连接信息。') }}</p>
    <el-button :disabled="busy" @click="apply(machine.id, { operation: 'recover' })">{{ tr(labels.recover) }}</el-button>
  </div>
  <div v-else class="actions">
    <el-button v-for="op in operations" :key="op" :disabled="busy || !machine.pin" @click="edit(op)">
      {{ tr(labels[op]) }}
    </el-button>
  </div>
  <el-dialog v-model="open" :title="tr(labels[operation])" width="min(480px, 94vw)" append-to-body @closed="clear">
    <p><code>{{ machine.user }}@{{ machine.host }} · {{ machine.port }}/TCP</code></p>
    <el-form label-position="top" @submit.prevent="submit">
      <template v-if="operation === 'port'">
        <p>{{ tr('请先在 VPS 防火墙和服务商安全组放行新 TCP 端口。面板会从本机验证新端口。') }}</p>
        <el-form-item :label="tr('新 SSH 端口')"><el-input-number v-model="port" :min="1" :max="65535" :precision="0" /></el-form-item>
      </template>
      <template v-else-if="operation === 'password'">
        <el-form-item :label="tr('远端账户新密码')"><el-input v-model="password" type="password" show-password autocomplete="new-password" /></el-form-item>
        <el-form-item :label="tr('再次输入新密码')"><el-input v-model="confirmation" type="password" autocomplete="new-password" /></el-form-item>
      </template>
      <template v-else>
        <p>{{ tr('整台 VPS 将只接受 SSH 公钥认证。面板会先测试已获授权的密钥，再应用并复测。') }}</p>
        <template v-if="machine.auth !== 'key'">
          <el-form-item :label="tr('本机私钥路径')"><el-input v-model="keyfile" placeholder="~/.ssh/id_ed25519" /></el-form-item>
          <el-form-item :label="tr('私钥口令（可选）')"><el-input v-model="passphrase" type="password" show-password autocomplete="off" /></el-form-item>
        </template>
      </template>
      <p v-if="error" role="alert">{{ tr(error) }}</p>
      <div class="actions">
        <el-button @click="open = false">{{ tr('取消') }}</el-button>
        <el-button type="primary" native-type="submit">{{ tr('应用并验证') }}</el-button>
      </div>
    </el-form>
  </el-dialog>
</template>
