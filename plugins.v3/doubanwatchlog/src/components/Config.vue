<script setup>
import { onMounted, reactive } from 'vue'

const props = defineProps({
  initialConfig: { type: Object, default: () => ({}) },
})

const emit = defineEmits(['save', 'close'])

const defaults = {
  enable: false,
  private: true,
  first: true,
  threshold: 80,
  user: '',
  exclude: '',
  cookie: '',
  wishlist_enabled: false,
  wishlist_users: '',
  wishlist_username: 'admin',
  wishlist_days: 7,
  wishlist_cron: '0 */6 * * *',
  wishlist_onlyonce: false,
  pc_month: 3,
  pc_num: 50,
  mobile_month: 2,
  mobile_num: 15,
}

const local = reactive({ ...defaults })

onMounted(() => {
  const incoming = props.initialConfig
  if (incoming && typeof incoming === 'object') {
    Object.keys(defaults).forEach(key => {
      if (incoming[key] !== undefined) local[key] = incoming[key]
    })
  }
})

function save() {
  const payload = JSON.parse(JSON.stringify(local))
  // 数字字段保持数值，避免后端收到字符串
  ;['threshold', 'pc_month', 'pc_num', 'mobile_month', 'mobile_num', 'wishlist_days'].forEach(key => {
    const parsed = Number(payload[key])
    payload[key] = Number.isFinite(parsed) ? parsed : defaults[key]
  })
  emit('save', payload)
}
</script>

<template>
  <div class="pa-2">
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

    <VRow dense class="mt-1">
      <VCol cols="12" md="4">
        <VTextField
          v-model="local.threshold"
          label="看完进度阈值(%)"
          placeholder="默认 80"
          density="compact"
          variant="outlined"
          type="number"
          hide-details
        />
      </VCol>
      <VCol cols="12" md="4">
        <VTextField
          v-model="local.user"
          label="媒体库用户名"
          placeholder="多个关键词以 , 分隔"
          density="compact"
          variant="outlined"
          hide-details
        />
      </VCol>
      <VCol cols="12" md="4">
        <VTextField
          v-model="local.exclude"
          label="媒体路径排除关键词"
          placeholder="多个关键词以 , 分隔"
          density="compact"
          variant="outlined"
          hide-details
        />
      </VCol>
    </VRow>

    <VRow dense class="mt-3">
      <VCol cols="12" md="4">
        <VSwitch v-model="local.wishlist_enabled" label="启用豆瓣想看自动订阅" color="primary" hide-details density="comfortable" />
      </VCol>
      <VCol cols="12" md="4">
        <VSwitch v-model="local.wishlist_onlyonce" label="保存后立即同步一次" color="primary" hide-details density="comfortable" />
      </VCol>
      <VCol cols="12" md="4">
        <VTextField v-model="local.wishlist_days" label="新条目回溯天数" type="number" min="1" max="90" density="compact" variant="outlined" hide-details />
      </VCol>
      <VCol cols="12">
        <VTextField v-model="local.wishlist_users" label="豆瓣用户 ID" placeholder="多个 ID 用英文逗号分隔" density="compact" variant="outlined" hide-details />
      </VCol>
      <VCol cols="12" md="6">
        <VTextField v-model="local.wishlist_username" label="订阅归属 MoviePilot 用户" placeholder="admin" density="compact" variant="outlined" hide-details />
      </VCol>
      <VCol cols="12" md="6">
        <VTextField v-model="local.wishlist_cron" label="想看同步计划（5 段 cron）" placeholder="0 */6 * * *" density="compact" variant="outlined" hide-details />
      </VCol>
    </VRow>

    <VRow dense class="mt-1">
      <VCol cols="12">
        <VTextField
          v-model="local.cookie"
          label="豆瓣 cookie"
          placeholder="留空则每次从 cookiecloud 获取"
          density="compact"
          variant="outlined"
          hide-details
        />
      </VCol>
    </VRow>

    <VRow dense class="mt-1">
      <VCol cols="12" md="3">
        <VTextField
          v-model="local.pc_month"
          label="大屏幕显示月份数"
          placeholder="默认 3 个月，最少两个月"
          density="compact"
          variant="outlined"
          type="number"
          hide-details
        />
      </VCol>
      <VCol cols="12" md="3">
        <VTextField
          v-model="local.pc_num"
          label="大屏幕每月最多显示数"
          placeholder="50"
          density="compact"
          variant="outlined"
          type="number"
          hide-details
        />
      </VCol>
      <VCol cols="12" md="3">
        <VTextField
          v-model="local.mobile_month"
          label="小屏幕显示月份数"
          placeholder="默认 2 个月，最少两个月"
          density="compact"
          variant="outlined"
          type="number"
          hide-details
        />
      </VCol>
      <VCol cols="12" md="3">
        <VTextField
          v-model="local.mobile_num"
          label="小屏幕每月最多显示数"
          placeholder="15"
          density="compact"
          variant="outlined"
          type="number"
          hide-details
        />
      </VCol>
    </VRow>

    <VAlert
      type="info"
      variant="tonal"
      density="compact"
      class="mt-3"
      text="想看同步读取豆瓣用户公开 RSS，无需 cookie；填写豆瓣个人主页 URL 中的用户 ID。按下方 5 段 cron 计划检查回溯天数内的新条目，默认每 6 小时一次。成功处理后按豆瓣 ID 去重；失败记录仍在 RSS 中时会继续重试，并通过 MoviePilot 消息渠道推送失败原因。RSS 只包含近期动态，无法拉取完整想看历史。订阅归属请填写实际存在的 MoviePilot 用户名。"
    />
    <VAlert
      type="info"
      variant="tonal"
      density="compact"
      class="mt-2"
      text="TMDB 映射疑似空壳时，会尝试用续集标题匹配母剧和季号；季号、年份或集数信息无法唯一确认时会跳过并记录失败原因。"
    />
    <VAlert
      type="info"
      variant="tonal"
      density="compact"
      class="mt-2"
      text="同步规则：剧集第 1 集进度达到阈值记「在看」，第 2 集起起播即记「在看」，最后一集达到阈值记「看过」；电影起播即记「在看」，达到阈值（或 Emby「已标记为已播放」/ Jellyfin 停止时达到阈值）记「看过」；已看过的条目二刷不降级。电影进度判定需 Jellyfin 的 webhook 勾选「Playback Progress」，Emby 没有进度事件，会在暂停或停止时按播放进度补记。"
    />

    <div class="d-flex justify-end ga-2 mt-4">
      <VBtn variant="text" @click="emit('close')">取消</VBtn>
      <VBtn color="primary" @click="save">保存</VBtn>
    </div>
  </div>
</template>
