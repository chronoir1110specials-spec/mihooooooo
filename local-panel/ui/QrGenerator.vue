<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { tr } from './locale'

type Node = {
  id: string
  name: string
  port: number
  protocol: string
  status: string
  internalExit?: boolean
  exitNode?: string
}
type Machine = { id: string; name: string; pin: string; nodes: Node[] }
type Chain = { id: string; routes: { entryNode: string }[] }
const props = defineProps<{
  machines: Machine[]
  busy: boolean
  api: <T = unknown>(action: string, data?: object) => Promise<T>
  task: (work: () => Promise<void>) => Promise<void>
  showQr: (uri: string, name: string) => Promise<void>
}>()
const source = ref<'saved' | 'link'>('saved')
const selected = ref('')
const link = ref('')
const supported = new Set([
  'vless',
  'vless-ws',
  'vmess',
  'trojan',
  'shadowsocks',
  'hysteria2',
  'tuic',
  'anytls',
])
const groups = computed(() =>
  props.machines
    .filter((m) => m.pin)
    .map((m) => ({
      id: m.id,
      name: m.name,
      nodes: m.nodes.filter(
        (n) =>
          n.status === '运行中' && !n.internalExit && supported.has(n.protocol),
      ),
    }))
    .filter((m) => m.nodes.length),
)
const selection = computed(() => {
  for (const group of groups.value) {
    const node = group.nodes.find((n) => n.id === selected.value)
    if (node) return { machine: group.id, node }
  }
})
watch(
  groups,
  () => {
    if (!selection.value) selected.value = groups.value[0]?.nodes[0]?.id || ''
  },
  { immediate: true },
)

function generate() {
  return props.task(async () => {
    if (source.value === 'link') {
      const uri = link.value.trim()
      if (
        !/^(?:vless|vmess|trojan|ss|hysteria2|hy2|tuic|anytls):\/\/[^\s]+$/i.test(
          uri,
        )
      )
        throw new Error(tr('请输入完整的单条节点分享链接'))
      await props.showQr(uri, tr('节点'))
      return
    }
    const target = selection.value
    if (!target) return
    const { node, machine } = target
    // Managed routes use the same verification checks as the route page.
    const chain = node.exitNode
      ? (await props.api<Chain[]>('chain-list')).find((c) =>
          c.routes.some((r) => r.entryNode === node.id),
        )
      : undefined
    const uri = chain
      ? await props.api<string>('chain-export', {
          key: chain.id,
          entryNode: node.id,
          format: 'shadowrocket',
        })
      : await props.api<string>('service', {
          id: machine,
          nodeId: node.id,
          operation: 'share',
        })
    await props.showQr(uri, node.name)
  })
}
</script>

<template>
  <div class="heading">
    <h1>{{ tr('生成二维码') }}</h1>
  </div>
  <section class="panel settings">
    <el-form label-position="top" :disabled="busy" @submit.prevent="generate">
      <el-form-item :label="tr('来源')">
        <el-radio-group v-model="source">
          <el-radio-button value="saved">{{
            tr('已保存节点')
          }}</el-radio-button>
          <el-radio-button value="link">{{
            tr('粘贴分享链接')
          }}</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="source === 'saved'" :label="tr('选择节点')">
        <el-select
          v-model="selected"
          filterable
          :placeholder="tr('选择节点')"
          :no-data-text="tr('暂无可生成二维码的节点')"
        >
          <el-option-group
            v-for="group in groups"
            :key="group.id"
            :label="group.name"
          >
            <el-option
              v-for="node in group.nodes"
              :key="node.id"
              :value="node.id"
              :label="node.name"
            />
          </el-option-group>
        </el-select>
      </el-form-item>
      <el-form-item v-else :label="tr('节点分享链接')">
        <el-input
          v-model="link"
          type="textarea"
          :rows="3"
          placeholder="vless://…"
          spellcheck="false"
          autocomplete="off"
        />
      </el-form-item>
      <el-button
        type="primary"
        native-type="submit"
        :loading="busy"
        :disabled="source === 'saved' ? !selection : !link.trim()"
      >
        {{ tr('生成小火箭二维码') }}
      </el-button>
    </el-form>
  </section>
</template>
