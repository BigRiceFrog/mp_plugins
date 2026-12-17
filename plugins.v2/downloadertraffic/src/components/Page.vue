<script setup>
import { ref, computed, onMounted, watch, nextTick } from 'vue'
import CalendarPanel from './CalendarPanel.vue'
import PieChart from './PieChart.vue'
import { useNarrow } from '../composables/useNarrow'
const props = defineProps({
  api: {
    type: Object,
    default: () => ({}),
  },
  pluginId: {
    type: String,
    default: 'downloadertraffic',
  },
  hideTitle: {
    type: Boolean,
    default: false,
  },
})
const emit = defineEmits(['close'])

// 窄屏（手机 / 桌面窄弹窗）判定：按组件自身宽度，而不是视口宽度
const { target: rootEl, narrow, width: rootWidth } = useNarrow(640)
// 超窄（≤380px 容器）：日期框换到独占一行，避免「2026 年 11 月」被截断
const tiny = computed(() => rootWidth.value > 0 && rootWidth.value < 380)
// 够宽（≥900px）：饼图排成 2×2，否则单列
const roomy = computed(() => rootWidth.value >= 900)

const period = ref('month')
const value = ref('')
const loading = ref(false)
const error = ref('')
const records = ref([])
const totalUp = ref(0)
const totalDown = ref(0)
// 后端 API 路由由 MoviePilot 以「插件类名 DownloaderTraffic」为前缀注册
const pid = computed(() => {
  const v = props.pluginId
  return v && v !== 'downloadertraffic' ? v : 'DownloaderTraffic'
})
const base = computed(() => `plugin/${pid.value}`)

// 立即采集 / 解除限速
const collectBusy = ref(false)
const resetBusy = ref(false)
const actionMsg = ref('')
async function doCollect() {
  collectBusy.value = true
  actionMsg.value = ''
  try {
    const r = await props.api.get(`${base.value}/collect`)
    const payload = r?.data ?? r
    actionMsg.value = payload?.ok ? '已触发采集，稍后自动刷新' : `采集失败：${payload?.error || ''}`
  } catch (e) {
    actionMsg.value = `采集请求失败：${e?.message || e}`
  } finally {
    collectBusy.value = false
    setTimeout(load, 800)
  }
}
async function doReset() {
  resetBusy.value = true
  actionMsg.value = ''
  try {
    const r = await props.api.post(`${base.value}/reset-limit`)
    const payload = r?.data ?? r
    actionMsg.value = payload?.ok
      ? `已解除 ${payload.reset_count ?? 0} 个下载器的上传限速`
      : `解除失败：${payload?.error || ''}`
  } catch (e) {
    actionMsg.value = `解除请求失败：${e?.message || e}`
  } finally {
    resetBusy.value = false
  }
}
function fmtBytes(n) {
  const num = Number(n || 0)
  if (num >= 1024 ** 4) return (num / 1024 ** 4).toFixed(2) + ' TB'
  if (num >= 1024 ** 3) return (num / 1024 ** 3).toFixed(2) + ' GB'
  if (num >= 1024 ** 2) return (num / 1024 ** 2).toFixed(2) + ' MB'
  if (num >= 1024) return (num / 1024).toFixed(2) + ' KB'
  return num + ' B'
}
function fmtBytesParts(n) {
  const num = Number(n || 0)
  if (num >= 1024 ** 4) return { val: (num / 1024 ** 4).toFixed(2), unit: 'TB' }
  if (num >= 1024 ** 3) return { val: (num / 1024 ** 3).toFixed(2), unit: 'GB' }
  if (num >= 1024 ** 2) return { val: (num / 1024 ** 2).toFixed(2), unit: 'MB' }
  if (num >= 1024) return { val: (num / 1024).toFixed(2), unit: 'KB' }
  return { val: String(num), unit: 'B' }
}
function fmtRatio(up, down) {
  const u = Number(up || 0)
  const d = Number(down || 0)
  return d > 0 ? (u / d).toFixed(2) : '—'
}
function pad2(n) { return String(n).padStart(2, '0') }
function defaultValue() {
  const d = new Date()
  if (period.value === 'year') return String(d.getFullYear())
  if (period.value === 'month') return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}`
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`
}
function unwrap(res) {
  if (res && typeof res === 'object' && !Array.isArray(res) && 'data' in res &&
      ('status' in res || 'statusText' in res || 'headers' in res)) {
    return res.data
  }
  return res
}
async function load() {
  loading.value = true
  error.value = ''
  if (!value.value) value.value = defaultValue()
  try {
    const q = new URLSearchParams({ period: period.value, value: value.value })
    const r1 = await props.api.get(`${base.value}/records?${q.toString()}`)
    const rec = unwrap(r1) || {}
    records.value = rec.data || []
    totalUp.value = rec.total_uploaded || 0
    totalDown.value = rec.total_downloaded || 0
  } catch (e) {
    error.value = e?.message || '加载失败'
  } finally {
    loading.value = false
  }
}
onMounted(() => {
  pieDay.value = defaultDay()
  pieMonth.value = defaultMonth()
  pieYear.value = defaultYear()
  load()
  loadDayPie()
  loadMonthPie()
  loadYearPie()
  loadAllPie()
})
watch(period, () => {
  value.value = defaultValue()
  nextTick(load)
})

const upParts = computed(() => fmtBytesParts(totalUp.value))
const downParts = computed(() => fmtBytesParts(totalDown.value))
const ratioVal = computed(() => fmtRatio(totalUp.value, totalDown.value))
const activeSitesCount = computed(() => {
  const s = new Set()
  for (const r of records.value || []) {
    if (r && r.site && r.site !== 'GLOBAL') s.add(r.site)
  }
  return s.size
})
const activeDlCount = computed(() => {
  const s = new Set()
  for (const r of records.value || []) {
    if (r && r.downloader) s.add(r.downloader)
  }
  return s.size
})

// ============================================================
// 上传流量饼图：今日 / 本月 / 今年 / 历史总计，四张同款实心饼图
// ============================================================
const pieDay = ref('')
const pieMonth = ref('')
const pieYear = ref('')
const dayPie = ref([])
const monthPie = ref([])
const yearPie = ref([])
const allPie = ref([])
const dayPieLoading = ref(false)
const monthPieLoading = ref(false)
const yearPieLoading = ref(false)
const allPieLoading = ref(false)

function defaultDay() {
  const d = new Date()
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`
}
function defaultMonth() {
  const d = new Date()
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}`
}
function defaultYear() {
  return String(new Date().getFullYear())
}
function aggregateBySite(rows) {
  const map = new Map()
  for (const r of rows || []) {
    if (!r || r.site === 'GLOBAL') continue
    map.set(r.site, (map.get(r.site) || 0) + Number(r.uploaded || 0))
  }
  return Array.from(map, ([label, value]) => ({ label, value }))
}
async function loadDayPie() {
  dayPieLoading.value = true
  try {
    const r = await props.api.get(`${base.value}/records?period=day&value=${pieDay.value}`)
    const rec = unwrap(r) || {}
    dayPie.value = aggregateBySite(rec.data || [])
  } catch (e) {
    dayPie.value = []
  } finally {
    dayPieLoading.value = false
  }
}
async function loadMonthPie() {
  monthPieLoading.value = true
  try {
    const r = await props.api.get(`${base.value}/records?period=month&value=${pieMonth.value}`)
    const rec = unwrap(r) || {}
    monthPie.value = aggregateBySite(rec.data || [])
  } catch (e) {
    monthPie.value = []
  } finally {
    monthPieLoading.value = false
  }
}
async function loadYearPie() {
  yearPieLoading.value = true
  try {
    const v = pieYear.value || defaultYear()
    const r = await props.api.get(`${base.value}/records?period=year&value=${v}`)
    const rec = unwrap(r) || {}
    yearPie.value = aggregateBySite(rec.data || [])
  } catch (e) {
    yearPie.value = []
  } finally {
    yearPieLoading.value = false
  }
}
async function loadAllPie() {
  allPieLoading.value = true
  try {
    const r = await props.api.get(`${base.value}/records?period=all`)
    const rec = unwrap(r) || {}
    allPie.value = aggregateBySite(rec.data || [])
  } catch (e) {
    allPie.value = []
  } finally {
    allPieLoading.value = false
  }
}

const PAGE_SIZE = 15
const detailPage = ref(1)
const totalRecords = computed(() => (records.value || []).length)
const totalPages = computed(() => Math.max(1, Math.ceil(totalRecords.value / PAGE_SIZE)))
const pagedRecords = computed(() => {
  const start = (detailPage.value - 1) * PAGE_SIZE
  return (records.value || []).slice(start, start + PAGE_SIZE)
})
const pageRangeStart = computed(() => (totalRecords.value ? (detailPage.value - 1) * PAGE_SIZE + 1 : 0))
const pageRangeEnd = computed(() => Math.min(detailPage.value * PAGE_SIZE, totalRecords.value))
function goPage(p) {
  const target = Math.min(Math.max(1, p), totalPages.value)
  detailPage.value = target
}
watch(records, () => {
  detailPage.value = 1
})
</script>

<template>
  <div ref="rootEl" class="dt-page" :class="{ 'dt-narrow': narrow, 'dt-tiny': tiny }">
    <div class="dt-header">
      <div class="dt-header-row">
        <div class="dt-title-wrap">
          <div class="dt-title-icon">
            <VIcon icon="mdi-swap-vertical-bold" size="18" />
          </div>
          <div class="dt-title">下载器流量统计</div>
        </div>
        <VBtn icon="mdi-close" variant="text" class="dt-close" aria-label="关闭" @click="emit('close')" />
        <div class="dt-header-actions">
          <VSelect
            v-model="period"
            :items="[
              { title: '按日', value: 'day' },
              { title: '按月', value: 'month' },
              { title: '按年', value: 'year' },
            ]"
            density="compact"
            hide-details
            class="dt-period"
            variant="outlined"
          />
          <div class="dt-date">
            <CalendarPanel v-model="value" :mode="period" @close="load" />
          </div>
          <VBtn icon="mdi-refresh" variant="text" :loading="loading" class="dt-refresh" aria-label="刷新" @click="load" />
          <div v-if="!narrow" class="dt-vsep" />
          <div class="dt-buttons">
            <VBtn
              color="primary"
              variant="tonal"
              density="comfortable"
              :loading="collectBusy"
              class="dt-action"
              @click="doCollect"
            >立即采集</VBtn>
            <VBtn
              color="warning"
              variant="tonal"
              density="comfortable"
              :loading="resetBusy"
              class="dt-action"
              @click="doReset"
            >解除限速</VBtn>
          </div>
        </div>
      </div>
    </div>
    <VDivider />
    <div v-if="actionMsg" class="dt-notice">
      <VAlert density="compact" variant="tonal" :type="actionMsg.includes('失败') ? 'error' : 'success'">
        {{ actionMsg }}
      </VAlert>
    </div>
    <div v-if="error" class="text-error dt-notice">{{ error }}</div>

    <!-- KPI 概览卡片：语义色竖条 + 图标 + 数值单位分层 -->
    <div class="dt-cards">
      <div class="dt-kpi-card is-up">
        <div class="dt-kpi-top">
          <span class="dt-kpi-label">上传流量</span>
          <span class="dt-kpi-ico">↑</span>
        </div>
        <div class="dt-kpi">{{ upParts.val }}<span class="dt-kpi-unit">{{ upParts.unit }}</span></div>
        <div class="dt-kpi-foot">共 {{ activeSitesCount }} 个活跃站点</div>
      </div>
      <div class="dt-kpi-card is-down">
        <div class="dt-kpi-top">
          <span class="dt-kpi-label">下载流量</span>
          <span class="dt-kpi-ico">↓</span>
        </div>
        <div class="dt-kpi">{{ downParts.val }}<span class="dt-kpi-unit">{{ downParts.unit }}</span></div>
        <div class="dt-kpi-foot">{{ activeDlCount }} 个下载器汇总</div>
      </div>
      <div class="dt-kpi-card is-ratio">
        <div class="dt-kpi-top">
          <span class="dt-kpi-label">分享率</span>
          <span class="dt-kpi-ico">×</span>
        </div>
        <div class="dt-kpi">{{ ratioVal }}</div>
        <div class="dt-kpi-foot">{{ totalDown > 0 ? (totalUp >= totalDown ? '健康 · 高于 1.0' : '偏低 · 低于 1.0') : '暂无下载基数' }}</div>
      </div>
    </div>

    <VCard class="dt-section" variant="outlined">
      <div class="dt-section-head">
        <span class="dt-section-title">上传流量分布</span>
        <span v-if="!narrow" class="dt-section-meta">悬停扇区或图例可联动高亮</span>
      </div>
      <div class="dt-section-body">
        <div class="dt-pies" :class="{ 'dt-pies-roomy': roomy }">
          <VCard variant="tonal" class="dt-pie-card">
            <div class="dt-pie-head">
              <span class="dt-pie-title">今日上传</span>
              <div class="dt-pie-date">
                <CalendarPanel v-model="pieDay" mode="day" @close="loadDayPie" />
              </div>
            </div>
            <PieChart
              :items="dayPie"
              :loading="dayPieLoading"
              :narrow="narrow"
            />
          </VCard>
          <VCard variant="tonal" class="dt-pie-card">
            <div class="dt-pie-head">
              <span class="dt-pie-title">本月上传</span>
              <div class="dt-pie-date">
                <CalendarPanel v-model="pieMonth" mode="month" @close="loadMonthPie" />
              </div>
            </div>
            <PieChart
              :items="monthPie"
              :loading="monthPieLoading"
              :narrow="narrow"
            />
          </VCard>
          <VCard variant="tonal" class="dt-pie-card">
            <div class="dt-pie-head">
              <span class="dt-pie-title">今年上传</span>
              <div class="dt-pie-date">
                <CalendarPanel v-model="pieYear" mode="year" @close="loadYearPie" />
              </div>
            </div>
            <PieChart
              :items="yearPie"
              :loading="yearPieLoading"
              :narrow="narrow"
            />
          </VCard>
          <VCard variant="tonal" class="dt-pie-card">
            <div class="dt-pie-head">
              <span class="dt-pie-title">历史总计上传</span>
              <span class="dt-pie-badge">全部历史</span>
            </div>
            <PieChart
              :items="allPie"
              :loading="allPieLoading"
              :narrow="narrow"
            />
          </VCard>
        </div>
      </div>
    </VCard>

    <VCard class="dt-section" variant="outlined">
      <div class="dt-section-head">
        <span class="dt-section-title">明细数据</span>
        <span v-if="records.length" class="dt-section-meta">共 {{ records.length }} 条记录</span>
      </div>
      <div class="dt-section-body">
        <!-- 窄屏：卡片列表 -->
        <div v-if="narrow" class="dt-rec-list">
          <div v-if="!pagedRecords.length" class="dt-empty">暂无数据</div>
          <div v-for="(r, i) in pagedRecords" :key="`${detailPage}-${i}`" class="dt-rec">
            <div class="dt-rec-main">
              <span class="dt-rec-site">{{ r.site }}</span>
              <div class="dt-rec-sub">
                <span class="dt-dl-pill">{{ r.downloader }}</span>
                <span class="dt-ratio-pill">×{{ fmtRatio(r.uploaded, r.downloaded) }}</span>
              </div>
            </div>
            <div class="dt-rec-nums">
              <span class="dt-up">↑ {{ fmtBytes(r.uploaded) }}</span>
              <span class="dt-down">↓ {{ fmtBytes(r.downloaded) }}</span>
            </div>
          </div>
        </div>
        <!-- 宽屏：表格 -->
        <template v-else>
          <VDataTable
            :items="pagedRecords"
            :items-per-page="-1"
            density="compact"
            hide-default-footer
            :headers="[
              { title: '站点', key: 'site' },
              { title: '下载器', key: 'downloader' },
              { title: '上传', key: 'uploaded', align: 'end' },
              { title: '下载', key: 'downloaded', align: 'end' },
              { title: '分享率', key: 'ratio', align: 'end', sortable: false },
            ]"
          >
            <template #item.downloader="{ item }">
              <span class="dt-dl-pill">{{ item.downloader }}</span>
            </template>
            <template #item.uploaded="{ item }">
              <span class="dt-up dt-num">{{ fmtBytes(item.uploaded) }}</span>
            </template>
            <template #item.downloaded="{ item }">
              <span class="dt-down dt-num">{{ fmtBytes(item.downloaded) }}</span>
            </template>
            <template #item.ratio="{ item }">
              <span class="dt-ratio-pill">{{ fmtRatio(item.uploaded, item.downloaded) }}</span>
            </template>
          </VDataTable>
        </template>

        <!-- 通用分页栏（宽窄屏均可用） -->
        <div v-if="totalRecords > PAGE_SIZE" class="dt-pager-bar">
          <span class="dt-pager-info">
            第 {{ pageRangeStart }}–{{ pageRangeEnd }} 条，共 {{ totalRecords }} 条
          </span>
          <div class="dt-pager">
            <button
              type="button"
              class="dt-page-btn"
              :disabled="detailPage <= 1"
              @click="goPage(1)"
            >首页</button>
            <button
              type="button"
              class="dt-page-btn"
              :disabled="detailPage <= 1"
              @click="goPage(detailPage - 1)"
            >上一页</button>
            <span class="dt-page-cur">{{ detailPage }} / {{ totalPages }}</span>
            <button
              type="button"
              class="dt-page-btn"
              :disabled="detailPage >= totalPages"
              @click="goPage(detailPage + 1)"
            >下一页</button>
            <button
              type="button"
              class="dt-page-btn"
              :disabled="detailPage >= totalPages"
              @click="goPage(totalPages)"
            >末页</button>
          </div>
        </div>
      </div>
    </VCard>
  </div>
</template>

<style scoped>
.dt-page {
  --dt-up: #10b981;
  --dt-up-soft: rgba(16, 185, 129, 0.14);
  --dt-down: #3b82f6;
  --dt-down-soft: rgba(59, 130, 246, 0.14);
  --dt-ratio: #8b5cf6;
  --dt-ratio-soft: rgba(139, 92, 246, 0.14);
  --dt-border: rgba(128, 128, 128, 0.18);
  width: 100%;
  max-width: 100%;
  padding-bottom: calc(16px + env(safe-area-inset-bottom, 0px));
  box-sizing: border-box;
}

/* ---------- 顶栏 ---------- */
.dt-header { width: 100%; }
.dt-header-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 14px;
}
.dt-title-wrap {
  order: 0;
  flex: 0 1 auto;
  display: flex;
  align-items: center;
  gap: 8px;
  margin-right: 8px;
  min-width: 0;
}
.dt-title-icon {
  width: 30px;
  height: 30px;
  border-radius: 9px;
  display: grid;
  place-items: center;
  background: rgb(var(--v-theme-primary, 99 102 241) / 0.14);
  color: rgb(var(--v-theme-primary, 99 102 241));
  flex: 0 0 auto;
}
.dt-title {
  min-width: 0;
  font-size: 1.05rem;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.dt-header-actions {
  order: 1;
  flex: 1 1 auto;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 8px;
}
.dt-close { order: 2; }
.dt-period { flex: 0 0 auto; width: 104px; }
.dt-date { flex: 0 1 220px; min-width: 0; }
.dt-refresh { flex: 0 0 auto; }
.dt-vsep {
  width: 1px;
  height: 22px;
  background: var(--dt-border);
  margin: 0 2px;
}
.dt-buttons { display: flex; gap: 8px; flex: 0 0 auto; }
.dt-action { flex: 0 0 auto; min-height: 36px; }

.dt-narrow .dt-header-row { padding: 8px 10px; row-gap: 8px; }
.dt-narrow .dt-title-wrap { flex: 1 1 auto; margin-right: 0; }
.dt-narrow .dt-title { font-size: 1rem; }
.dt-narrow .dt-close { order: 1; }
.dt-narrow .dt-header-actions { order: 2; flex: 1 1 100%; justify-content: flex-start; row-gap: 8px; }
.dt-narrow .dt-period { flex: 0 0 108px; width: 108px; }
.dt-narrow .dt-date { flex: 1 1 130px; }
.dt-narrow .dt-buttons { flex: 1 1 100%; }
.dt-narrow .dt-action { flex: 1 1 0; min-width: 0; min-height: 40px; }

.dt-tiny .dt-period { order: 1; }
.dt-tiny .dt-refresh { order: 2; margin-left: auto; }
.dt-tiny .dt-date { order: 3; flex: 1 1 100%; }
.dt-tiny .dt-buttons { order: 4; }
.dt-tiny .dt-pie-date :deep(input) { font-size: 13px; }

.dt-notice { padding: 12px 14px 0; }
.dt-narrow .dt-notice { padding: 8px 10px 0; }

/* ---------- KPI 概览卡片 ---------- */
.dt-cards {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  padding: 14px 14px 4px;
}
.dt-kpi-card {
  position: relative;
  padding: 13px 14px 13px 16px;
  border-radius: 12px;
  border: 1px solid var(--dt-border);
  background: rgba(128, 128, 128, 0.05);
  overflow: hidden;
  min-width: 0;
}
.dt-kpi-card::before {
  content: "";
  position: absolute;
  inset: 0 auto 0 0;
  width: 3px;
  background: var(--accent, var(--dt-up));
}
.dt-kpi-card.is-up { --accent: var(--dt-up); --accent-soft: var(--dt-up-soft); }
.dt-kpi-card.is-down { --accent: var(--dt-down); --accent-soft: var(--dt-down-soft); }
.dt-kpi-card.is-ratio { --accent: var(--dt-ratio); --accent-soft: var(--dt-ratio-soft); }
.dt-kpi-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 6px;
}
.dt-kpi-label { font-size: 12px; opacity: 0.72; font-weight: 500; }
.dt-kpi-ico {
  width: 22px;
  height: 22px;
  border-radius: 7px;
  display: grid;
  place-items: center;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 12px;
  font-weight: 700;
  flex: 0 0 auto;
}
.dt-kpi {
  font-size: 1.45rem;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.25;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.dt-kpi-unit {
  font-size: 0.78rem;
  font-weight: 600;
  opacity: 0.65;
  margin-left: 3px;
}
.dt-kpi-foot {
  margin-top: 4px;
  font-size: 11px;
  opacity: 0.55;
}
.dt-narrow .dt-cards { gap: 8px; padding: 10px 10px 2px; }
.dt-narrow .dt-kpi-card { padding: 10px 8px 10px 11px; }
.dt-narrow .dt-kpi { font-size: 1.05rem; }
.dt-narrow .dt-kpi-unit { font-size: 0.68rem; }
.dt-narrow .dt-kpi-ico { width: 18px; height: 18px; font-size: 10px; }
.dt-narrow .dt-kpi-label { font-size: 11px; }
.dt-narrow .dt-kpi-foot { display: none; }

/* ---------- 内容区块卡片 ---------- */
.dt-section { margin: 12px 14px; border-color: var(--dt-border); border-radius: 12px; }
.dt-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--dt-border);
}
.dt-section-title {
  font-size: 0.98rem;
  font-weight: 600;
  line-height: 1.4;
}
.dt-section-meta { font-size: 11.5px; opacity: 0.55; }
.dt-section-body { padding: 14px 16px; }
.dt-narrow .dt-section { margin: 10px; }
.dt-narrow .dt-section-head { padding: 10px 12px; }
.dt-narrow .dt-section-title { font-size: 0.95rem; }
.dt-narrow .dt-section-body { padding: 10px 12px 12px; }

/* ---------- 实心饼图区块 ---------- */
.dt-pies {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
}
.dt-pies-roomy {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}
.dt-pie-card {
  padding: 14px;
  min-width: 0;
  border-radius: 12px;
}
.dt-pie-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}
.dt-pie-title { font-size: 14px; font-weight: 600; }
.dt-pie-badge {
  padding: 2px 8px;
  border-radius: 7px;
  font-size: 11px;
  opacity: 0.72;
  border: 1px solid var(--dt-border);
}
.dt-pie-date { flex: 0 1 210px; min-width: 0; }
.dt-narrow .dt-pie-card { padding: 12px; }
.dt-narrow .dt-pie-date { flex: 1 1 180px; }

/* ---------- 明细数据 ---------- */
.dt-dl-pill {
  display: inline-block;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 11.5px;
  border: 1px solid var(--dt-border);
  opacity: 0.85;
  white-space: nowrap;
}
.dt-ratio-pill {
  display: inline-block;
  padding: 1px 7px;
  border-radius: 6px;
  font-size: 11.5px;
  font-weight: 600;
  background: var(--dt-ratio-soft);
  color: var(--dt-ratio);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.dt-num { font-variant-numeric: tabular-nums; font-weight: 600; }
.dt-up { color: var(--dt-up); }
.dt-down { color: var(--dt-down); }

.dt-rec-list { display: flex; flex-direction: column; }
.dt-rec {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 0;
  border-bottom: 1px solid var(--dt-border);
}
.dt-rec:last-child { border-bottom: none; }
.dt-rec-main { display: flex; flex-direction: column; gap: 4px; min-width: 0; flex: 1 1 auto; }
.dt-rec-site { font-size: 14px; font-weight: 600; overflow-wrap: anywhere; }
.dt-rec-sub { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.dt-rec-nums {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
  flex: 0 0 auto;
  font-size: 13px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.dt-pager-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
  padding-top: 12px;
  margin-top: 8px;
  border-top: 1px solid var(--dt-border);
}
.dt-pager-info {
  font-size: 12px;
  opacity: 0.62;
  font-variant-numeric: tabular-nums;
}
.dt-pager {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.dt-page-btn {
  all: unset;
  cursor: pointer;
  padding: 4px 10px;
  border-radius: 7px;
  font-size: 12px;
  line-height: 1.4;
  border: 1px solid var(--dt-border);
  background: rgba(128, 128, 128, 0.06);
  transition: background 0.14s ease, border-color 0.14s ease, opacity 0.14s ease;
  -webkit-tap-highlight-color: transparent;
}
.dt-page-btn:hover:not(:disabled) {
  background: rgb(var(--v-theme-primary, 99 102 241) / 0.12);
  border-color: rgb(var(--v-theme-primary, 99 102 241) / 0.4);
  color: rgb(var(--v-theme-primary, 99 102 241));
}
.dt-page-btn:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}
.dt-page-cur {
  min-width: 52px;
  text-align: center;
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  opacity: 0.85;
}
.dt-narrow .dt-pager-bar {
  justify-content: center;
}
.dt-empty { padding: 16px 0; text-align: center; font-size: 13px; opacity: 0.6; }
</style>
