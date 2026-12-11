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
  ;['threshold', 'pc_month', 'pc_num', 'mobile_month', 'mobile_num'].forEach(key => {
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
          label="Jellyfin 看完进度阈值(%)"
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
      text="需要开启媒体服务器的 webhook；豆瓣 cookie 建议通过 CookieCloud 同步，手动填写也可以（不异地登录有效期很久）。"
    />
    <VAlert
      type="info"
      variant="tonal"
      density="compact"
      class="mt-2"
      text="本版本只在「看完」时同步：Emby 勾选通知里的「已标记为已播放」，Jellyfin 依赖播放停止时达到进度阈值（或手动标记已播放）。开始播放仅记日志不写豆瓣。剧集第 1 集写「在看」，最后一集写「看过」。"
    />

    <div class="d-flex justify-end ga-2 mt-4">
      <VBtn variant="text" @click="emit('close')">取消</VBtn>
      <VBtn color="primary" @click="save">保存</VBtn>
    </div>
  </div>
</template>
