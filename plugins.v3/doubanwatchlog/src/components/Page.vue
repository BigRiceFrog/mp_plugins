<script setup>
import { computed, onMounted, ref, watch } from 'vue'

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: 'DouBanWatchLog' },
})

const MONTHS_PER_PAGE = 6

const base = computed(() => `plugin/${props.pluginId}`)
const groups = ref([])
const wishlistHistory = ref([])
const loading = ref(false)
const pending = ref('')
const keyword = ref('')
const page = ref(1)
const pages = ref(1)
const total = ref(0)
const unrated = ref(0)
const hasMore = ref(false)
const currentMonth = ref('')
const expanded = ref({})
const hovered = ref({ title: '', value: 0 })
const snackbar = ref({ show: false, text: '', color: 'success' })

function unwrap(response) {
  if (response && Object.prototype.hasOwnProperty.call(response, 'success')) {
    if (response.success === false) throw new Error(response.message || '操作失败')
    return response.data
  }
  return response?.data ?? response
}

function notify(text, color = 'success') {
  snackbar.value = { show: true, text, color }
}

function statusText(value) {
  return value === 'collect' ? '看过' : '在看'
}

function statusColor(value) {
  return value === 'collect' ? 'primary' : 'info'
}

function shortDate(value) {
  if (!value) return ''
  return String(value).slice(5, 10)
}

function isOpen(group, index) {
  if (keyword.value.trim()) return true
  const flag = expanded.value[group.key]
  if (flag !== undefined) return flag
  if (group.key === currentMonth.value) return true
  const hasCurrent = groups.value.some(row => row.key === currentMonth.value)
  return index === 0 && !hasCurrent
}

function toggle(group, index) {
  expanded.value[group.key] = !isOpen(group, index)
}

async function loadWishlistHistory() {
  try {
    const data = unwrap(await props.api.get(base.value + '/wishlist-history'))
    wishlistHistory.value = data?.items || []
  } catch (error) {
    // 想看记录不可用时不影响档案页。
  }
}

function refreshAll() {
  load(true)
  loadWishlistHistory()
}

async function load(reset = false) {
  if (reset) {
    page.value = 1
    groups.value = []
    expanded.value = {}
  }
  loading.value = true
  try {
    const params = new URLSearchParams({
      page: String(page.value),
      size: String(MONTHS_PER_PAGE),
      keyword: keyword.value.trim(),
    })
    const data = unwrap(await props.api.get(`${base.value}/items?${params.toString()}`))
    const incoming = data?.groups || []
    groups.value = reset ? incoming : groups.value.concat(incoming)
    total.value = data?.total || 0
    unrated.value = data?.unrated ?? 0
    pages.value = data?.pages || 1
    hasMore.value = Boolean(data?.has_more)
    currentMonth.value = data?.current_month || ''
  } catch (error) {
    notify(error.message || '读取档案列表失败', 'error')
  } finally {
    loading.value = false
  }
}

function loadMore() {
  if (!hasMore.value || loading.value) return
  page.value += 1
  load()
}

async function submit(group, item, star) {
  if (pending.value) return
  pending.value = item.title
  try {
    const data = unwrap(await props.api.post(`${base.value}/rate`, { title: item.title, rating: star }))
    const wasUnrated = !item.rating
    item.rating = data?.rating ?? star
    item.rated_at = data?.rated_at || item.rated_at
    if (wasUnrated && item.rating) {
      group.unrated = Math.max(0, (group.unrated || 0) - 1)
      unrated.value = Math.max(0, unrated.value - 1)
    }
    notify(`《${item.subject_name}》已打 ${star} 星`)
  } catch (error) {
    notify(error.message || '打分失败', 'error')
  } finally {
    pending.value = ''
  }
}

async function markPlayed(group, item) {
  if (pending.value || item.status === 'collect') return
  pending.value = item.title
  try {
    await props.api.post(`${base.value}/played`, { title: item.title })
    item.status = 'collect'
    notify(`《${item.subject_name}》已标记为看过`)
  } catch (error) {
    notify(error.message || '标记看过失败', 'error')
  } finally {
    pending.value = ''
  }
}

function hoverValue(item, star) {
  if (pending.value === item.title) return 0
  hovered.value = { title: item.title, value: star }
}

function activeStars(item) {
  return hovered.value.title === item.title ? hovered.value.value : (item.rating || 0)
}

let searchTimer = null
watch(keyword, () => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => load(true), 350)
})

onMounted(() => { load(true); loadWishlistHistory() })
</script>

<template>
  <VContainer fluid class="pa-4">
    <div class="d-flex flex-wrap align-center ga-3 mb-4">
      <div class="text-h6">豆瓣档案</div>
      <VChip :color="unrated ? 'warning' : 'success'" variant="tonal" size="small">
        {{ unrated ? `待打分 ${unrated}` : '全部已打分' }}
      </VChip>
      <VChip variant="text" size="small" class="text-medium-emphasis">共 {{ total }} 部</VChip>
      <VSpacer />
      <VTextField
        v-model="keyword"
        density="compact"
        variant="outlined"
        placeholder="搜索标题"
        prepend-inner-icon="mdi-magnify"
        hide-details
        clearable
        style="max-width: 240px"
      />
      <VBtn
        icon="mdi-refresh"
        variant="text"
        size="small"
        :loading="loading"
        @click="refreshAll"
      />
    </div>

    <VCard v-if="wishlistHistory.length" variant="outlined" class="mb-4" elevation="0">
      <VCardTitle class="text-subtitle-2">豆瓣想看同步记录</VCardTitle>
      <VDivider />
      <VList density="compact" class="py-0">
        <VListItem v-for="row in wishlistHistory.slice(0, 8)" :key="row.douban_id">
          <VListItemTitle>{{ row.title }}</VListItemTitle>
          <VListItemSubtitle>
            {{ row.action === 'subscribe' ? '已订阅 TMDB ' + row.tmdbid + (row.season ? ' S' + String(row.season).padStart(2, '0') : '') : row.action === 'exist' ? '媒体库已存在' : '待处理' }}
            <span v-if="row.error"> · {{ row.error }}</span>
          </VListItemSubtitle>
        </VListItem>
      </VList>
    </VCard>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <div v-if="!loading && !groups.length" class="text-medium-emphasis text-body-2 py-10 text-center">
      还没记录。看完的剧集或电影会自动出现在这里。
    </div>

    <VCard
      v-for="(group, index) in groups"
      :key="group.key"
      variant="outlined"
      class="mb-3 month-card"
      elevation="0"
    >
      <div class="month-header d-flex align-center ga-2 px-3 py-2" @click="toggle(group, index)">
        <VIcon
          :icon="isOpen(group, index) ? 'mdi-chevron-down' : 'mdi-chevron-right'"
          size="20"
        />
        <span class="text-subtitle-2 font-weight-medium">{{ group.label }}</span>
        <VChip size="x-small" variant="tonal">{{ group.count }} 部</VChip>
        <VChip v-if="group.unrated" size="x-small" color="warning" variant="tonal">
          待打分 {{ group.unrated }}
        </VChip>
      </div>

      <VDivider v-if="isOpen(group, index)" />

      <div v-if="isOpen(group, index)" class="pa-3">
        <VRow dense>
          <VCol v-for="item in group.items" :key="item.title" cols="6" sm="4" md="3" lg="2">
            <VCard variant="tonal" class="d-flex flex-column h-100" elevation="0">
              <div class="poster-slot">
                <VImg
                  v-if="item.poster"
                  :src="item.poster"
                  aspect-ratio="2/3"
                  cover
                  class="poster-image"
                >
                  <template #placeholder>
                    <div class="d-flex align-center justify-center fill-height">
                      <VIcon icon="mdi-image-outline" size="28" />
                    </div>
                  </template>
                </VImg>
                <div v-else class="d-flex align-center justify-center fill-height">
                  <VIcon icon="mdi-filmstrip-box-multiple" size="28" />
                </div>
                <VChip
                  :color="statusColor(item.status)"
                  size="x-small"
                  variant="flat"
                  class="poster-badge"
                >
                  {{ statusText(item.status) }}
                </VChip>
                <VBtn
                  v-if="item.status !== 'collect'"
                  icon="mdi-check-bold"
                  size="x-small"
                  color="success"
                  variant="flat"
                  class="poster-action"
                  :loading="pending === item.title"
                  title="标记为看过"
                  @click.stop="markPlayed(group, item)"
                />
              </div>

              <div class="pa-2 d-flex flex-column flex-grow-1">
                <div class="text-body-2 font-weight-medium title-line" :title="item.subject_name">
                  {{ item.subject_name }}
                </div>
                <div class="text-caption text-medium-emphasis mt-1">
                  {{ item.type }}<template v-if="shortDate(item.timestamp)"> · {{ shortDate(item.timestamp) }}</template>
                </div>

                <div class="d-flex align-center mt-auto pt-2 star-row">
                  <VIcon
                    v-for="star in 5"
                    :key="star"
                    :icon="star <= activeStars(item) ? 'mdi-star' : 'mdi-star-outline'"
                    :color="star <= activeStars(item) ? 'warning' : undefined"
                    size="18"
                    class="star-icon"
                    :class="{ 'star-disabled': pending === item.title }"
                    @mouseenter="hoverValue(item, star)"
                    @mouseleave="hovered = { title: '', value: 0 }"
                    @click="submit(group, item, star)"
                  />
                  <VProgressCircular
                    v-if="pending === item.title"
                    indeterminate
                    size="14"
                    width="2"
                    class="ml-1"
                  />
                  <VSpacer />
                  <span v-if="item.rating" class="text-caption text-medium-emphasis">
                    已评
                  </span>
                </div>
              </div>
            </VCard>
          </VCol>
        </VRow>
      </div>
    </VCard>

    <div v-if="hasMore" class="d-flex justify-center mt-2">
      <VBtn variant="tonal" size="small" :loading="loading" @click="loadMore">
        加载更早的月份
      </VBtn>
    </div>

    <VSnackbar v-model="snackbar.show" :color="snackbar.color" timeout="2400" location="bottom">
      {{ snackbar.text }}
    </VSnackbar>
  </VContainer>
</template>

<style scoped>
.month-card {
  overflow: hidden;
}

.month-header {
  cursor: pointer;
  user-select: none;
}

.poster-slot {
  position: relative;
  width: 100%;
  aspect-ratio: 2 / 3;
  overflow: hidden;
  background: rgba(255, 255, 255, 0.04);
}

.poster-image {
  width: 100%;
  height: 100%;
}

.poster-badge {
  position: absolute;
  top: 6px;
  left: 6px;
}

.poster-action {
  position: absolute;
  top: 6px;
  right: 6px;
}

.title-line {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  line-height: 1.25;
}

.star-row {
  gap: 1px;
}

.star-icon {
  cursor: pointer;
  transition: transform 0.12s ease;
}

.star-icon:hover {
  transform: scale(1.16);
}

.star-disabled {
  pointer-events: none;
  opacity: 0.5;
}
</style>
