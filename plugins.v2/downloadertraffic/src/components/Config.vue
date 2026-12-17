<script setup>
import { ref, computed, onMounted } from 'vue'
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
  initialConfig: {
    type: Object,
    default: () => ({}),
  },
})
const emit = defineEmits(['save', 'close'])

// 窄屏（手机 / 桌面窄弹窗）判定
const { target: rootEl, narrow } = useNarrow(640)

// 后端 API 路由以插件类名 DownloaderTraffic 为前缀注册
const pid = computed(() => {
  const v = props.pluginId
  return v && v !== 'downloadertraffic' ? v : 'DownloaderTraffic'
})
const base = computed(() => `plugin/${pid.value}`)

function unwrap(res) {
  if (res && typeof res === 'object' && !Array.isArray(res) && 'data' in res &&
      ('status' in res || 'statusText' in res || 'headers' in res)) {
    return res.data
  }
  return res
}

const local = ref({
  enabled: false,
  cron: '*/30 * * * *',
  downloaders: [],
  upload_threshold_gb: 0,
  limit_speed_kb: 0,
  limit_download_kb: 0,
  recovery_speed_kb: 0,
  recovery_download_kb: 0,
  recovery_cron: '30 0 1 * *',
  retention_days: 0,
  site_domain_map: '',
})

const downloaderItems = ref([])
const loadingItems = ref(false)
const collectBusy = ref(false)
const limitBusy = ref(false)
const resetBusy = ref(false)
const actionMsg = ref('')
// 清空历史数据：二次确认对话框
const clearDialog = ref(false)
const clearInput = ref('')
const clearBusy = ref(false)
const clearOk = computed(() => clearInput.value.trim() === '清空')

function showAction(msg, isError = false) {
  actionMsg.value = isError ? msg : `✅ ${msg}`
}

async function doCollect() {
  collectBusy.value = true
  actionMsg.value = ''
  try {
    const r = await props.api.get(`${base.value}/collect`)
    const payload = r?.data ?? r
    showAction(payload?.ok ? '已触发采集，可稍后打开详情页查看' : `采集失败：${payload?.error || ''}`, !payload?.ok)
  } catch (e) {
    showAction(`采集请求失败：${e?.message || e}`, true)
  } finally {
    collectBusy.value = false
  }
}

async function doTestLimit() {
  limitBusy.value = true
  actionMsg.value = ''
  try {
    const r = await props.api.post(`${base.value}/test-limit`)
    const payload = r?.data ?? r
    showAction(
      payload?.ok
        ? `已按超限限速 上传${payload.upload_kb ?? 0}/下载${payload.download_kb ?? 0} KB/s 设置 ${payload.applied_count ?? 0} 个下载器`
        : `操作失败：${payload?.error || ''}`,
      !payload?.ok
    )
  } catch (e) {
    showAction(`请求失败：${e?.message || e}`, true)
  } finally {
    limitBusy.value = false
  }
}

async function doReset() {
  resetBusy.value = true
  actionMsg.value = ''
  try {
    const r = await props.api.post(`${base.value}/reset-limit`)
    const payload = r?.data ?? r
    showAction(
      payload?.ok
        ? `已按恢复限速 上传${payload.upload_kb ?? 0}/下载${payload.download_kb ?? 0} KB/s 设置 ${payload.reset_count ?? 0} 个下载器`
        : `操作失败：${payload?.error || ''}`,
      !payload?.ok
    )
  } catch (e) {
    showAction(`请求失败：${e?.message || e}`, true)
  } finally {
    resetBusy.value = false
  }
}

function openClearDialog() {
  clearInput.value = ''
  clearDialog.value = true
}
function closeClearDialog() {
  clearDialog.value = false
  clearInput.value = ''
}
async function doClear() {
  clearBusy.value = true
  actionMsg.value = ''
  try {
    const r = await props.api.post(`${base.value}/clear`)
    const payload = r?.data ?? r
    if (payload?.ok) {
      showAction(`已清空历史数据（records ${payload.deleted_records ?? 0} / snapshots ${payload.deleted_snapshots ?? 0}），下次采集重新入账`)
      clearDialog.value = false
    } else {
      showAction(`清空失败：${payload?.error || ''}`, true)
    }
  } catch (e) {
    showAction(`请求失败：${e?.message || e}`, true)
  } finally {
    clearBusy.value = false
    clearInput.value = ''
  }
}

onMounted(async () => {
  const c = props.initialConfig || {}
  const dl = c.downloaders
  local.value = {
    enabled: Boolean(c.enabled),
    cron: c.cron || '*/30 * * * *',
    downloaders: Array.isArray(dl) ? dl : ((dl || '').split(',').filter(Boolean)),
    upload_threshold_gb: c.upload_threshold_gb || 0,
    limit_speed_kb: c.limit_speed_kb || 0,
    limit_download_kb: c.limit_download_kb || 0,
    recovery_speed_kb: c.recovery_speed_kb || 0,
    recovery_download_kb: c.recovery_download_kb || 0,
    recovery_cron: c.recovery_cron || '30 0 1 * *',
    retention_days: c.retention_days ?? 0,
    site_domain_map: c.site_domain_map || '',
  }

  if (props.api && props.api.get) {
    loadingItems.value = true
    try {
      const res = await props.api.get(`${base.value}/downloaders`)
      const body = unwrap(res) || {}
      const payload = Array.isArray(body) ? body : (body.data ?? body)
      downloaderItems.value = Array.isArray(payload) ? payload : []
    } catch (e) {
      console.error('读取下载器列表失败', e)
    } finally {
      loadingItems.value = false
    }
  }
})

function save() {
  emit('save', { ...local.value })
}
</script>

<template>
  <div ref="rootEl" class="dt-config" :class="{ 'dt-narrow': narrow }">
    <div class="dt-header">
      <div class="dt-header-row">
        <div class="dt-title-wrap">
          <div class="dt-title-icon">
            <VIcon icon="mdi-cog-outline" size="18" />
          </div>
          <div class="dt-title">下载器流量统计 · 配置</div>
        </div>
        <div class="dt-header-actions">
          <VBtn icon="mdi-content-save" variant="text" color="primary" aria-label="保存" @click="save" />
          <VBtn icon="mdi-close" variant="text" aria-label="关闭" @click="emit('close')" />
        </div>
      </div>
    </div>
    <VDivider />

    <div class="dt-body">
      <div v-if="actionMsg">
        <VAlert density="compact" variant="tonal" :type="actionMsg.includes('失败') ? 'error' : 'success'">
          {{ actionMsg }}
        </VAlert>
      </div>

      <!-- 快捷测试操作栏 -->
      <div class="dt-actions">
        <VBtn color="primary" variant="tonal" class="dt-action-btn" :loading="collectBusy" @click="doCollect">立即采集流量</VBtn>
        <VBtn color="warning" variant="tonal" class="dt-action-btn" :loading="limitBusy" @click="doTestLimit">测试限速</VBtn>
        <VBtn color="success" variant="tonal" class="dt-action-btn" :loading="resetBusy" @click="doReset">测试月初恢复</VBtn>
      </div>

      <!-- 分组 1：基础与采集 -->
      <VCard variant="outlined" class="dt-panel">
        <div class="dt-panel-head"><span class="dt-panel-title">基础与采集</span></div>
        <div class="dt-panel-body">
          <div class="dt-switch-row">
            <div>
              <div class="dt-switch-title">启用插件</div>
              <div class="dt-switch-sub">开启后按 Cron 周期自动采集下载器流量</div>
            </div>
            <VSwitch v-model="local.enabled" color="primary" hide-details density="compact" />
          </div>
          <div class="dt-grid">
            <VTextField
              v-model="local.cron"
              label="采集周期 (Cron 表达式)"
              placeholder="*/30 * * * *"
              variant="outlined"
              density="compact"
              hint="默认每 30 分钟采集一次"
              persistent-hint
            />
            <VSelect
              v-model="local.downloaders"
              :items="downloaderItems"
              :loading="loadingItems"
              label="指定下载器（留空=全部）"
              multiple
              chips
              clearable
              variant="outlined"
              density="compact"
              hint="从 MP 已配置下载器中选择；留空则统计全部"
              persistent-hint
            />
          </div>
        </div>
      </VCard>

      <!-- 分组 2：月度限速与恢复策略 -->
      <VCard variant="outlined" class="dt-panel">
        <div class="dt-panel-head"><span class="dt-panel-title">月度限速与恢复策略</span></div>
        <div class="dt-panel-body">
          <div class="dt-grid">
            <VTextField
              v-model.number="local.upload_threshold_gb"
              label="月度上传阈值 (GB)"
              type="number"
              placeholder="0"
              variant="outlined"
              density="compact"
              hint="自然月累计上传达标后触发全局限速；0=不启用"
              persistent-hint
            />
            <VTextField
              v-model="local.recovery_cron"
              label="月初恢复触发时间 (Cron)"
              placeholder="30 0 1 * *"
              variant="outlined"
              density="compact"
              hint="默认每月 1 号 00:30（30 0 1 * *）"
              persistent-hint
            />
            <VTextField
              v-model.number="local.limit_speed_kb"
              label="超限上传限速 (KB/s)"
              type="number"
              placeholder="0"
              variant="outlined"
              density="compact"
              hint="0=达到阈值也不限上传"
              persistent-hint
            />
            <VTextField
              v-model.number="local.limit_download_kb"
              label="超限下载限速 (KB/s)"
              type="number"
              placeholder="0"
              variant="outlined"
              density="compact"
              hint="0=达到阈值也不限下载"
              persistent-hint
            />
            <VTextField
              v-model.number="local.recovery_speed_kb"
              label="月初恢复上传限速 (KB/s)"
              type="number"
              placeholder="0"
              variant="outlined"
              density="compact"
              hint="如 4096=4M/s；0=完全放开"
              persistent-hint
            />
            <VTextField
              v-model.number="local.recovery_download_kb"
              label="月初恢复下载限速 (KB/s)"
              type="number"
              placeholder="0"
              variant="outlined"
              density="compact"
              hint="0=完全放开"
              persistent-hint
            />
          </div>
        </div>
      </VCard>

      <!-- 分组 3：数据保留与站点映射 -->
      <VCard variant="outlined" class="dt-panel">
        <div class="dt-panel-head"><span class="dt-panel-title">数据保留与站点映射</span></div>
        <div class="dt-panel-body dt-stack">
          <VTextField
            v-model.number="local.retention_days"
            label="历史数据保留天数 (天)"
            type="number"
            placeholder="0"
            variant="outlined"
            density="compact"
            hint="0=保留全部历史（默认，历史总计饼图才有意义）；填 >0 则自动清理超期记录"
            persistent-hint
          />
          <VTextarea
            v-model="local.site_domain_map"
            label="手动站点域名映射"
            rows="3"
            variant="outlined"
            density="compact"
            placeholder="AGSVPT=tracker.agsvpt.cn"
            hint="每行一条「站点名=域名」，多个域名用逗号分隔；用于 tracker 域名与站点域名不一致的情况"
            persistent-hint
          />
        </div>
      </VCard>

      <!-- 危险操作隔离区 -->
      <div class="dt-danger-zone">
        <div class="dt-danger-text">
          <div class="dt-danger-title">危险操作：清空历史数据</div>
          <div class="dt-danger-sub">永久删除所有已采集流量记录与基准快照，不可恢复</div>
        </div>
        <VBtn color="error" variant="tonal" density="comfortable" @click="openClearDialog">清空历史数据</VBtn>
      </div>
    </div>

    <VDialog
      v-model="clearDialog"
      :max-width="narrow ? 'calc(100vw - 32px)' : 440"
      persistent
    >
      <VCard>
        <VCardTitle class="text-error">清空全部历史数据？</VCardTitle>
        <VCardText>
          <p>此操作将<strong>永久删除</strong>插件已采集的所有历史流量记录（含种子基准快照），<strong>不可恢复</strong>。</p>
          <p>清空后，下一次采集会以各种子当前累计值为基准<strong>重新入账</strong>。</p>
          <VTextField
            v-model="clearInput"
            label="请输入「清空」以确认"
            variant="outlined"
            density="compact"
            class="mt-2"
            :disabled="clearBusy"
            @keyup.enter="clearOk && !clearBusy && doClear()"
          />
        </VCardText>
        <VCardActions>
          <VSpacer />
          <VBtn variant="text" :disabled="clearBusy" @click="closeClearDialog">取消</VBtn>
          <VBtn
            color="error"
            variant="tonal"
            :disabled="!clearOk"
            :loading="clearBusy"
            @click="doClear"
          >确认清空</VBtn>
        </VCardActions>
      </VCard>
    </VDialog>
  </div>
</template>

<style scoped>
.dt-config {
  --dt-border: rgba(128, 128, 128, 0.18);
  width: 100%;
  max-width: 100%;
  box-sizing: border-box;
}

.dt-header { width: 100%; }
.dt-header-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
}
.dt-title-wrap {
  flex: 1 1 auto;
  display: flex;
  align-items: center;
  gap: 8px;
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
.dt-header-actions { display: flex; align-items: center; gap: 4px; flex: 0 0 auto; }

.dt-body {
  padding: 16px;
  max-width: 720px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  box-sizing: border-box;
}

.dt-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid var(--dt-border);
  background: rgba(128, 128, 128, 0.05);
}

.dt-panel {
  border-color: var(--dt-border);
  border-radius: 12px;
}
.dt-panel-head {
  padding: 10px 14px;
  border-bottom: 1px solid var(--dt-border);
}
.dt-panel-title {
  font-size: 0.92rem;
  font-weight: 600;
}
.dt-panel-body {
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.dt-stack { gap: 14px; }

.dt-switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 12px;
  border-radius: 10px;
  border: 1px solid var(--dt-border);
  background: rgba(128, 128, 128, 0.04);
}
.dt-switch-title { font-size: 13.5px; font-weight: 600; }
.dt-switch-sub { font-size: 11.5px; opacity: 0.62; }

.dt-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px 12px;
}

.dt-danger-zone {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 14px;
  border-radius: 12px;
  border: 1px dashed rgba(239, 68, 68, 0.45);
  background: rgba(239, 68, 68, 0.08);
}
.dt-danger-text { min-width: 0; flex: 1 1 200px; }
.dt-danger-title { font-size: 13px; font-weight: 600; color: #ef4444; }
.dt-danger-sub { font-size: 11.5px; opacity: 0.68; margin-top: 2px; }

.dt-narrow .dt-header-row { padding: 8px 10px; }
.dt-narrow .dt-title { font-size: 1rem; }
.dt-narrow .dt-body {
  padding: 12px 10px calc(24px + env(safe-area-inset-bottom, 0px));
  max-width: none;
}
.dt-narrow .dt-grid { grid-template-columns: minmax(0, 1fr); }
.dt-narrow .dt-action-btn { flex: 1 1 calc(50% - 4px); min-width: 0; }
</style>
