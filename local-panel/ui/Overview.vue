<script setup lang="ts">
import { tr } from './locale'
import { computed, onMounted, onBeforeUnmount, ref, watch, nextTick } from 'vue'
import { init, use, type EChartsType } from 'echarts/core'
import { LineChart } from 'echarts/charts'
import {
  TooltipComponent,
  GridComponent,
  LegendComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
use([
  LineChart,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  CanvasRenderer,
])
type Data = Record<string, any>
const p = defineProps<{
  machines: Data[]
  api: <T = unknown>(a: string, d?: object) => Promise<T>
}>()
const stats = ref<Data>({ samples: [], users: [] }),
  message = ref(''),
  selected = ref(''),
  subscriber = ref(''),
  element = ref<HTMLDivElement>()
const nodes = computed(() =>
  p.machines.flatMap((m) =>
    m.nodes.map((n: Data) => ({ ...n, machine: m.name })),
  ),
)
const points = computed(() =>
  stats.value.samples
    .filter(
      (s: Data) =>
        (!selected.value || s.node === selected.value) &&
        (!subscriber.value || s.users?.[subscriber.value]),
    )
    .slice()
    .sort((a: Data, b: Data) => a.at - b.at),
)
let chart: EChartsType | undefined, observer: ResizeObserver | undefined
async function draw() {
  await nextTick()
  if (!element.value) return
  chart = chart || init(element.value)
  chart.setOption(
    {
      grid: { left: 64, right: 22, top: 42, bottom: 43 },
      legend: { textStyle: { color: '#5c4570' } },
      tooltip: {
        trigger: 'axis',
        backgroundColor: 'rgba(255, 248, 252, 0.96)',
        borderColor: '#e8cbe0',
        textStyle: { color: '#2f213d' },
      },
      xAxis: {
        type: 'category',
        axisLine: { lineStyle: { color: '#e5cde0' } },
        axisLabel: { color: '#756188' },
        data: points.value.map((s: Data) =>
          new Date(s.at * 1000).toLocaleTimeString(),
        ),
      },
      yAxis: {
        type: 'value',
        axisLabel: { color: '#756188' },
        splitLine: { lineStyle: { color: '#f3e5ef', type: 'dashed' } },
      },
      series: subscriber.value
        ? [
            {
              name: tr('已计量') + ' MB',
              type: 'line',
              smooth: true,
              symbolSize: 7,
              areaStyle: { color: 'rgba(217, 83, 138, 0.14)' },
              data: points.value.map(
                (s: Data) =>
                  s.users[subscriber.value][selected.value ? 'node' : 'total'] /
                  1e6,
              ),
              color: '#d9538a',
            },
          ]
        : [
            {
              name: tr('上传 MB'),
              type: 'line',
              smooth: true,
              symbolSize: 7,
              areaStyle: { color: 'rgba(217, 83, 138, 0.13)' },
              data: points.value.map((s: Data) =>
                Number((s.up / 1e6).toFixed(3)),
              ),
              color: '#d9538a',
            },
            {
              name: tr('下载 MB'),
              type: 'line',
              smooth: true,
              symbolSize: 7,
              areaStyle: { color: 'rgba(139, 92, 246, 0.13)' },
              data: points.value.map((s: Data) =>
                Number((s.down / 1e6).toFixed(3)),
              ),
              color: '#8b5cf6',
            },
          ],
    },
    true,
  )
}
async function refresh() {
  try {
    stats.value = await p.api<Data>('catalog')
    if (!subscriber.value && !selected.value)
      selected.value = stats.value.samples[0]?.node || nodes.value[0]?.id || ''
    await draw()
  } catch (e) {
    message.value = (e as Error).message
  }
}
watch(subscriber, (value) => {
  selected.value = value ? '' : nodes.value[0]?.id || ''
})
watch([selected, subscriber], draw)
onMounted(async () => {
  await refresh()
  if (element.value) {
    observer = new ResizeObserver(() => chart?.resize())
    observer.observe(element.value)
  }
})
onBeforeUnmount(() => {
  observer?.disconnect()
  chart?.dispose()
})
</script>
<template>
  <div class="heading">
    <h1>{{ tr('运行总览') }}</h1>
    <el-button @click="refresh">{{ tr('刷新') }}</el-button>
  </div>
  <el-alert v-if="message" :title="message" type="error" />
  <div class="stats">
    <section
      v-for="[label, value] in [
        ['VPS', machines.length],
        ['节点实例', nodes.length],
        ['最近记录为运行中', nodes.filter((n) => n.status === '运行中').length],
        ['订阅用户', stats.users.length],
      ]"
      :key="label"
      class="panel"
    >
      <el-statistic :title="tr(String(label))" :value="Number(value)" />
    </section>
  </div>
  <section class="panel">
    <div class="heading">
      <h2>{{ tr(subscriber ? '用户流量趋势' : '节点流量趋势') }}</h2>
      <el-select
        v-model="subscriber"
        clearable
        :placeholder="tr('按用户查看')"
        :aria-label="tr('按用户查看')"
        style="width: 180px"
      >
        <el-option
          v-for="user in stats.users"
          :key="user.id"
          :value="user.id"
          :label="user.name"
        />
      </el-select>
      <el-select
        v-model="selected"
        :clearable="Boolean(subscriber)"
        :placeholder="tr('全部节点')"
        :aria-label="tr('节点')"
        style="width: 225px"
        ><el-option
          v-for="n in nodes"
          :key="n.id"
          :value="n.id"
          :label="n.name"
      /></el-select>
    </div>
    <div ref="element" style="height: 285px" />
    <small v-if="!points.length">{{
      tr('暂无采样。可在「流量与事件」中采集或启用后台任务。')
    }}</small>
  </section>
  <section class="panel">
    <h2>{{ tr('用户 × 节点') }}</h2>
    <el-table
      :data="
        stats.users.flatMap((u: Data) =>
          Object.entries(u.usage).map(([id, bytes]) => ({
            name: u.name,
            node: nodes.find((n) => n.id === id)?.name || id,
            usage: (Number(bytes) / 1e6).toFixed(2) + ' MB',
          })),
        )
      "
      ><el-table-column prop="name" :label="tr('用户')" /><el-table-column
        prop="node"
        :label="tr('节点')" /><el-table-column
        prop="usage"
        :label="tr('已计量')"
    /></el-table>
  </section>
</template>
