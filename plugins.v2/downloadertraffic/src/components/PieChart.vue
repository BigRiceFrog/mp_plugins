<script setup>
import { computed, ref, onUnmounted } from 'vue'

// 纯 SVG 实心饼图（不依赖第三方图表库）：
// - items: [{label, value}]，内部按 value 从大到小排序
// - 主题自适应描边 + 悬停/点按弹出 + 扇区与图例双向联动高亮
// - 区分 mouse hover 与 touch/click，修复移动端 pointerenter+pointerdown 连发立即抵消的 bug
const props = defineProps({
  items: { type: Array, default: () => [] },
  title: { type: String, default: '' },
  subtitle: { type: String, default: '' },
  emptyText: { type: String, default: '暂无数据' },
  loading: { type: Boolean, default: false },
  narrow: { type: Boolean, default: false },
})

const PALETTE = [
  '#6366f1', '#10b981', '#3b82f6', '#f59e0b', '#ec4899',
  '#14b8a6', '#8b5cf6', '#f97316', '#06b6d4', '#84cc16',
  '#ef4444', '#a855f7', '#0ea5e9', '#eab308', '#f43f5e',
  '#22c55e', '#d946ef', '#64748b', '#7c3aed', '#e11d48',
]

const SIZE = 240
const CX = SIZE / 2
const CY = SIZE / 2
const R = 108

// 窄屏图例固定只露 10 行（超出可上下滑动），避免站点多时每张饼图被拉得很高。
const LEGEND_MAX_ROWS = 10

const sorted = computed(() => {
  return props.items
    .map((it) => ({ label: String(it.label || ''), value: Number(it.value || 0) }))
    .filter((it) => it.value > 0)
    .sort((a, b) => b.value - a.value)
})
const total = computed(() => sorted.value.reduce((s, it) => s + it.value, 0))

const segments = computed(() => {
  const segs = []
  let acc = 0
  const sum = total.value || 1
  for (const it of sorted.value) {
    const a1 = (acc / sum) * 2 * Math.PI
    acc += it.value
    const a2 = (acc / sum) * 2 * Math.PI
    const mid = (a1 + a2) / 2
    segs.push({
      ...it,
      a1,
      a2,
      mid,
      dx: (Math.sin(mid) * 6).toFixed(2),
      dy: (-Math.cos(mid) * 6).toFixed(2),
    })
  }
  return segs
})

function slicePath(s) {
  if (s.a2 - s.a1 >= 2 * Math.PI - 0.0001) {
    return `M ${CX} ${CY - R} A ${R} ${R} 0 1 1 ${CX} ${CY + R} A ${R} ${R} 0 1 1 ${CX} ${CY - R} Z`
  }
  const x1 = CX + R * Math.sin(s.a1)
  const y1 = CY - R * Math.cos(s.a1)
  const x2 = CX + R * Math.sin(s.a2)
  const y2 = CY - R * Math.cos(s.a2)
  const large = s.a2 - s.a1 > Math.PI ? 1 : 0
  return `M ${CX} ${CY} L ${x1.toFixed(2)} ${y1.toFixed(2)} A ${R} ${R} 0 ${large} 1 ${x2.toFixed(2)} ${y2.toFixed(2)} Z`
}
function labelPos(s) {
  const lr = R * 0.62
  return { x: CX + lr * Math.sin(s.mid), y: CY - lr * Math.cos(s.mid) }
}
function showLabel(s) {
  if (props.narrow) return false
  return s.a2 - s.a1 > 0.42
}
function pct(v) {
  return total.value ? (v / total.value) * 100 : 0
}
function fmtBytes(n) {
  const num = Number(n || 0)
  if (num >= 1024 ** 4) return (num / 1024 ** 4).toFixed(2) + ' TB'
  if (num >= 1024 ** 3) return (num / 1024 ** 3).toFixed(2) + ' GB'
  if (num >= 1024 ** 2) return (num / 1024 ** 2).toFixed(2) + ' MB'
  if (num >= 1024) return (num / 1024).toFixed(2) + ' KB'
  return num + ' B'
}

// ---------- 双向联动高亮 & Tooltip（桌面 hover / 移动端 click） ----------
const activeIdx = ref(null)
const pinnedIdx = ref(null)
let hideTimer = null

const currentIdx = computed(() => (pinnedIdx.value !== null ? pinnedIdx.value : activeIdx.value))

const activeItem = computed(() => {
  if (currentIdx.value === null) return null
  const s = segments.value[currentIdx.value]
  if (!s) return null
  return {
    label: s.label,
    value: s.value,
    pct: pct(s.value).toFixed(1),
    color: PALETTE[currentIdx.value % PALETTE.length],
  }
})

// 仅响应鼠标悬停；触屏上 pointerenter 会紧跟点击触发，忽略以避免立即抵消
function onMouseEnter(e, i) {
  if (e && e.pointerType && e.pointerType !== 'mouse') return
  if (pinnedIdx.value !== null) return
  activeIdx.value = i
}
function onMouseLeave(e) {
  if (e && e.pointerType && e.pointerType !== 'mouse') return
  activeIdx.value = null
}
// 移动端 / 桌面点击：锁定高亮并显示 3 秒（再点同一项则取消）
function onSelect(i) {
  clearTimeout(hideTimer)
  if (pinnedIdx.value === i) {
    pinnedIdx.value = null
    activeIdx.value = null
    return
  }
  pinnedIdx.value = i
  activeIdx.value = i
  hideTimer = setTimeout(() => {
    pinnedIdx.value = null
    activeIdx.value = null
  }, 3000)
}
function clearSelect() {
  clearTimeout(hideTimer)
  pinnedIdx.value = null
  activeIdx.value = null
}
onUnmounted(() => { clearTimeout(hideTimer) })
</script>

<template>
  <div class="pc-wrap" :class="{ 'pc-narrow': narrow }">
    <div v-if="title || subtitle || total > 0" class="pc-head">
      <span v-if="title" class="pc-title">{{ title }}</span>
      <span v-if="subtitle" class="pc-sub">{{ subtitle }}</span>
      <span v-if="total > 0" class="pc-total">共 {{ fmtBytes(total) }}</span>
    </div>
    <div v-if="sorted.length === 0" class="pc-empty">{{ loading ? '加载中...' : emptyText }}</div>
    <div v-else class="pc-body">
      <div class="pc-svg-wrap" @pointerleave="onMouseLeave">
        <div v-if="activeItem" class="pc-tip" @click.stop="clearSelect">
          <span class="pc-tip-dot" :style="{ background: activeItem.color }" />
          <span class="pc-tip-name">{{ activeItem.label }}</span>
          <span class="pc-tip-val">{{ fmtBytes(activeItem.value) }} ({{ activeItem.pct }}%)</span>
        </div>
        <svg
          :viewBox="`0 0 ${SIZE} ${SIZE}`"
          class="pc-svg"
          :class="{ 'has-hover': currentIdx !== null }"
        >
          <g v-for="(s, i) in segments" :key="s.label">
            <path
              class="pc-slice"
              :class="{ 'is-active': currentIdx === i }"
              :d="slicePath(s)"
              :fill="PALETTE[i % PALETTE.length]"
              :style="currentIdx === i ? { transform: `translate(${s.dx}px, ${s.dy}px)` } : undefined"
              role="button"
              :aria-label="`${s.label} ${fmtBytes(s.value)}`"
              @pointerenter="onMouseEnter($event, i)"
              @click.stop="onSelect(i)"
            />
            <text
              v-if="showLabel(s)"
              :x="labelPos(s).x"
              :y="labelPos(s).y"
              class="pc-slice-label"
              :class="{ 'is-active': currentIdx === i }"
              text-anchor="middle"
              dominant-baseline="middle"
            >{{ Math.round(pct(s.value)) }}%</text>
          </g>
        </svg>
      </div>
      <div class="pc-legend" :class="{ 'has-hover': currentIdx !== null }" @pointerleave="onMouseLeave">
        <div
          v-for="(s, i) in sorted"
          :key="s.label"
          class="pc-legend-item"
          :class="{ 'is-active': currentIdx === i }"
          role="button"
          tabindex="0"
          @pointerenter="onMouseEnter($event, i)"
          @click.stop="onSelect(i)"
          @keydown.enter.prevent="onSelect(i)"
        >
          <div class="pc-row-top">
            <span class="pc-dot" :style="{ background: PALETTE[i % PALETTE.length] }" />
            <span class="pc-name" :title="s.label">{{ s.label }}</span>
            <span class="pc-val">{{ fmtBytes(s.value) }}</span>
            <span class="pc-pct">{{ pct(s.value).toFixed(1) }}%</span>
          </div>
          <div class="pc-bar-track">
            <div
              class="pc-bar-fill"
              :style="{ width: pct(s.value).toFixed(1) + '%', background: PALETTE[i % PALETTE.length] }"
            />
          </div>
        </div>
      </div>
      <div v-if="narrow && sorted.length > LEGEND_MAX_ROWS" class="pc-more">
        共 {{ sorted.length }} 个站点，上下滑动查看
      </div>
    </div>
  </div>
</template>

<style scoped>
.pc-wrap { width: 100%; min-width: 0; }
.pc-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 0 10px;
  flex-wrap: wrap;
}
.pc-title { font-size: 14px; font-weight: 600; }
.pc-sub { font-size: 11.5px; color: rgb(var(--v-theme-on-surface, 128 128 128) / 0.6); }
.pc-total {
  padding: 2px 7px;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 600;
  color: rgb(var(--v-theme-primary, 99 102 241));
  background: rgb(var(--v-theme-primary, 99 102 241) / 0.13);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.pc-empty {
  padding: 28px 8px;
  text-align: center;
  font-size: 13px;
  color: rgb(var(--v-theme-on-surface, 128 128 128) / 0.5);
}
.pc-body {
  display: flex;
  gap: 20px 32px;
  align-items: center;
  flex-wrap: wrap;
}

.pc-svg-wrap {
  position: relative;
  flex: 0 0 220px;
  width: 220px;
  height: 220px;
  margin-inline: auto;
  touch-action: manipulation;
  -webkit-tap-highlight-color: transparent;
}
.pc-svg {
  width: 100%;
  height: 100%;
  display: block;
  overflow: visible;
  filter: drop-shadow(0 4px 12px rgba(0, 0, 0, 0.16));
}
.pc-slice {
  stroke: rgb(var(--v-theme-surface, 255 255 255));
  stroke-width: 1.5;
  stroke-linejoin: round;
  cursor: pointer;
  touch-action: manipulation;
  -webkit-tap-highlight-color: transparent;
  transition: opacity 0.16s ease, transform 0.18s cubic-bezier(0.22, 1, 0.36, 1), filter 0.16s ease;
}
.pc-svg.has-hover .pc-slice { opacity: 0.36; }
.pc-svg.has-hover .pc-slice.is-active {
  opacity: 1;
  filter: brightness(1.06) drop-shadow(0 3px 8px rgba(0, 0, 0, 0.28));
}
.pc-slice-label {
  font-size: 12.5px;
  fill: #fff;
  font-weight: 700;
  pointer-events: none;
  paint-order: stroke;
  stroke: rgba(0, 0, 0, 0.24);
  stroke-width: 2.2px;
  transition: opacity 0.16s ease;
}
.pc-svg.has-hover .pc-slice-label:not(.is-active) { opacity: 0.3; }

.pc-tip {
  position: absolute;
  left: 50%;
  top: -8px;
  transform: translate(-50%, -100%);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border-radius: 7px;
  background: rgba(15, 18, 28, 0.94);
  color: #fff;
  font-size: 12px;
  line-height: 1.2;
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.34);
  white-space: nowrap;
  z-index: 10;
  max-width: calc(100vw - 48px);
}
.pc-tip-dot { width: 8px; height: 8px; border-radius: 50%; flex: 0 0 auto; }
.pc-tip-name { font-weight: 600; overflow: hidden; text-overflow: ellipsis; max-width: 110px; }
.pc-tip-val { opacity: 0.9; font-variant-numeric: tabular-nums; }

.pc-legend {
  flex: 1 1 170px;
  min-width: 0;
  max-height: 220px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-right: 2px;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: thin;
}
.pc-legend::-webkit-scrollbar { width: 4px; }
.pc-legend::-webkit-scrollbar-thumb {
  background: rgba(128, 128, 128, 0.35);
  border-radius: 2px;
}
.pc-legend-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 5px 6px;
  border-radius: 7px;
  cursor: pointer;
  touch-action: manipulation;
  -webkit-tap-highlight-color: transparent;
  transition: background 0.14s ease, opacity 0.14s ease;
}
.pc-legend-item:hover,
.pc-legend-item.is-active {
  background: rgba(128, 128, 128, 0.12);
}
.pc-legend.has-hover .pc-legend-item:not(.is-active) { opacity: 0.42; }
.pc-row-top {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12.5px;
  line-height: 1.4;
  min-width: 0;
}
.pc-dot { width: 9px; height: 9px; border-radius: 50%; flex: 0 0 auto; }
.pc-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 500;
}
.pc-val {
  font-weight: 600;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.pc-pct {
  font-size: 11px;
  color: rgb(var(--v-theme-on-surface, 128 128 128) / 0.55);
  white-space: nowrap;
  min-width: 42px;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.pc-bar-track {
  height: 3px;
  border-radius: 99px;
  background: rgba(128, 128, 128, 0.16);
  overflow: hidden;
  margin-left: 16px;
}
.pc-bar-fill { height: 100%; border-radius: 99px; }

.pc-narrow .pc-svg-wrap { flex: 0 0 190px; width: 190px; height: 190px; }
.pc-narrow .pc-tip { top: 8px; transform: translate(-50%, 0); }
.pc-narrow .pc-legend {
  flex: 1 1 100%;
  max-height: calc(10 * 36px);
  overscroll-behavior: contain;
}
.pc-narrow .pc-legend-item { padding: 7px 6px; }
.pc-narrow .pc-more {
  flex: 1 1 100%;
  font-size: 11.5px;
  opacity: 0.55;
  text-align: center;
  padding-top: 2px;
}
</style>
