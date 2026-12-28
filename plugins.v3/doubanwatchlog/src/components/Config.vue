<script setup>
import { onMounted, reactive, ref } from 'vue'

const props = defineProps({
  initialConfig: { type: Object, default: () => ({}) },
})

const emit = defineEmits(['save', 'close'])

const defaults = {
  enable: false,
  private: true,
  first: true,
  threshold: 80,
  movie_watch_min_minutes: 30,
  user: '',
  exclude: '',
  cookie: '',
  wishlist_enabled: false,
  wishlist_users: '',
  wishlist_days: 7,
  wishlist_onlyonce: false,
  wishlist_cron: '0 */6 * * *',
  pc_month: 3,
  pc_num: 50,
  mobile_month: 2,
  mobile_num: 15,
}

const local = reactive({ ...defaults })
const showCookie = ref(false)

onMounted(() => {
  const incoming = props.initialConfig
  if (incoming && typeof incoming === 'object') {
    Object.keys(defaults).forEach(key => {
      if (incoming[key] !== undefined) local[key] = incoming[key]
    })
  }
})

function clampInt(value, fallback, min, max) {
  const parsed = Math.round(Number(value))
  if (!Number.isFinite(parsed)) return fallback
  if (max !== undefined) return Math.min(max, Math.max(min, parsed))
  return Math.max(min, parsed)
}

function save() {
  const payload = JSON.parse(JSON.stringify(local))
  payload.threshold = clampInt(payload.threshold, defaults.threshold, 1, 100)
  payload.movie_watch_min_minutes = clampInt(payload.movie_watch_min_minutes, defaults.movie_watch_min_minutes, 0, 600)
  payload.wishlist_days = clampInt(payload.wishlist_days, defaults.wishlist_days, 1, 90)
  payload.pc_month = clampInt(payload.pc_month, defaults.pc_month, 2)
  payload.pc_num = clampInt(payload.pc_num, defaults.pc_num, 1)
  payload.mobile_month = clampInt(payload.mobile_month, defaults.mobile_month, 2)
  payload.mobile_num = clampInt(payload.mobile_num, defaults.mobile_num, 1)
  payload.wishlist_cron = String(payload.wishlist_cron || '').trim() || defaults.wishlist_cron
  emit('save', payload)
}
</script>

<template>
  <div class="pa-2">
    <div class="text-subtitle-2 font-weight-medium mb-2">基础与同步规则</div>
    <VRow dense>
      <VCol cols="12" md="4">
        <VSwitch v-model="local.enable" label="启用插件" color="primary" hide-details density="comfortable" />
      </VCol>
      <VCol cols="12" md="4">
        <VSwitch v-model="local.private" label="仅自己可见" color="primary" hide-details density="comfortable" />
      </VCol>
      <VCol cols="12" md="4">
        <VSwitch v-model="local.first" label="第一集标记为在看" color="primary" hide-details density="comfortable" />
      </VCol>
    </VRow>

    <VRow dense class="mt-2">
      <VCol cols="12" md="4">
        <VTextField
          v-model="local.threshold"
          label="看完进度阈值"
          suffix="%"
          min="1"
          max="100"
          density="compact"
          variant="outlined"
          type="number"
          hint="默认 80%，用于第 1 集、最后一集与电影判定"
          persistent-hint
        />
      </VCol>
      <VCol cols="12" md="4">
        <VTextField
          v-model="local.movie_watch_min_minutes"
          label="电影标记在看最小时长"
          suffix="分钟"
          min="0"
          max="600"
          density="compact"
          variant="outlined"
          type="number"
          hint="默认 30 分钟，0 表示不限制；仅影响「在看」，不影响「看过」"
          persistent-hint
        />
      </VCol>
      <VCol cols="12" md="4">
        <VTextField
          v-model="local.user"
          label="媒体库用户名"
          placeholder="留空不限制"
          density="compact"
          variant="outlined"
          hint="多个关键词以英文逗号分隔"
          persistent-hint
        />
      </VCol>
      <VCol cols="12" md="4">
        <VTextField
          v-model="local.exclude"
          label="媒体路径排除关键词"
          placeholder="例如：纪录片,演唱会"
          density="compact"
          variant="outlined"
          hint="多个关键词以英文逗号分隔"
          persistent-hint
        />
      </VCol>
    </VRow>

    <VDivider class="my-4" />

    <div class="text-subtitle-2 font-weight-medium mb-2">豆瓣账号</div>
    <VRow dense>
      <VCol cols="12">
        <VTextField
          v-model="local.cookie"
          label="豆瓣 Cookie"
          placeholder="留空则每次从 CookieCloud 获取"
          :type="showCookie ? 'text' : 'password'"
          :append-inner-icon="showCookie ? 'mdi-eye-off' : 'mdi-eye'"
          density="compact"
          variant="outlined"
          hint="推荐留空并使用 CookieCloud 自动同步"
          persistent-hint
          @click:append-inner="showCookie = !showCookie"
        />
      </VCol>
    </VRow>

    <VDivider class="my-4" />

    <div class="text-subtitle-2 font-weight-medium mb-2">豆瓣想看自动订阅</div>
    <VRow dense>
      <VCol cols="12" md="4">
        <VSwitch v-model="local.wishlist_enabled" label="启用豆瓣想看自动订阅" color="primary" hide-details density="comfortable" />
      </VCol>
      <VCol cols="12" md="4">
        <VSwitch
          v-model="local.wishlist_onlyonce"
          label="保存后立即同步一次"
          color="primary"
          hide-details
          density="comfortable"
          :disabled="!local.wishlist_enabled"
        />
      </VCol>
      <VCol cols="12" md="4">
        <VTextField
          v-model="local.wishlist_days"
          label="首次同步回溯天数"
          suffix="天"
          type="number"
          min="1"
          max="90"
          density="compact"
          variant="outlined"
          :disabled="!local.wishlist_enabled"
          hint="范围 1–90 天"
          persistent-hint
        />
      </VCol>
      <VCol cols="12" md="8" class="mt-2">
        <VTextField
          v-model="local.wishlist_users"
          label="豆瓣用户 ID"
          placeholder="个人主页 URL 中的数字 ID，多个用英文逗号分隔"
          density="compact"
          variant="outlined"
          :disabled="!local.wishlist_enabled"
          hint="读取豆瓣公开 RSS，无需 Cookie"
          persistent-hint
        />
      </VCol>
      <VCol cols="12" md="4" class="mt-2">
        <VTextField
          v-model="local.wishlist_cron"
          label="定时同步 Cron 表达式"
          placeholder="0 */6 * * *"
          density="compact"
          variant="outlined"
          :disabled="!local.wishlist_enabled"
          hint="5 段 Cron，默认每 6 小时整点"
          persistent-hint
        />
      </VCol>
    </VRow>

    <VDivider class="my-4" />

    <div class="text-subtitle-2 font-weight-medium mb-2">首页看板显示</div>
    <VRow dense>
      <VCol cols="12" md="3">
        <VTextField
          v-model="local.pc_month"
          label="大屏幕显示月份数"
          suffix="个月"
          min="2"
          density="compact"
          variant="outlined"
          type="number"
          hint="默认 3 个月，最少 2"
          persistent-hint
        />
      </VCol>
      <VCol cols="12" md="3">
        <VTextField
          v-model="local.pc_num"
          label="大屏幕每月上限"
          suffix="部"
          min="1"
          density="compact"
          variant="outlined"
          type="number"
          hint="默认 50 部"
          persistent-hint
        />
      </VCol>
      <VCol cols="12" md="3">
        <VTextField
          v-model="local.mobile_month"
          label="小屏幕显示月份数"
          suffix="个月"
          min="2"
          density="compact"
          variant="outlined"
          type="number"
          hint="默认 2 个月，最少 2"
          persistent-hint
        />
      </VCol>
      <VCol cols="12" md="3">
        <VTextField
          v-model="local.mobile_num"
          label="小屏幕每月上限"
          suffix="部"
          min="1"
          density="compact"
          variant="outlined"
          type="number"
          hint="默认 15 部"
          persistent-hint
        />
      </VCol>
    </VRow>

    <VAlert
      type="info"
      variant="tonal"
      density="compact"
      class="mt-4"
      text="判定规则：剧集第 1 集进度达阈值、第 2 集起起播记「在看」，最后一集达阈值记「看过」；电影起播记「在看」，达阈值或标记已播放记「看过」；已看过二刷不降级。Jellyfin 进度判定需在 Webhook 勾选 Playback Progress；Emby 无进度事件，将在暂停/停止时补记。想看同步按豆瓣 ID 去重，TMDB 映射疑似空壳时会自动尝试匹配母剧和季号。"
    />

    <div class="d-flex justify-end ga-2 mt-4">
      <VBtn variant="text" @click="emit('close')">取消</VBtn>
      <VBtn color="primary" @click="save">保存</VBtn>
    </div>
  </div>
</template>
