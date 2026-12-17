<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: 'DouBanWatchLog' },
})

const emit = defineEmits(['action', 'switch', 'close'])

const MONTHS_PER_PAGE = 6
const RATING_LABELS = {
  1: '很差',
  2: '较差',
  3: '还行',
  4: '推荐',
  5: '力荐',
}

const base = computed(() => `plugin/${props.pluginId}`)
const groups = ref([])
const loading = ref(false)
const pendingMap = reactive({})
const keyword = ref('')
const filterMode = ref('all') // 'all' | 'do' | 'collect' | 'unrated'
const page = ref(1)
const pages = ref(1)
const total = ref(0)
const unrated = ref(0)
const hasMore = ref(false)
const currentMonth = ref('')
const expanded = ref({})
const hovered = ref({ title: '', value: 0 })
const snackbar = ref({ show: false, text: '', color: 'success' })

const searchKeyword = computed(() => String(keyword.value ?? '').trim())

const filteredGroups = computed(() => {
  if (filterMode.value === 'all') return groups.value
  return groups.value
    .map(group => {
      const items = (group.items || []).filter(item => {
        if (filterMode.value === 'unrated') return !item.rating
        if (filterMode.value === 'collect') return item.status === 'collect'
        if (filterMode.value === 'do') return item.status !== 'collect'
        return true
      })
      if (!items.length) return null
      return {
        ...group,
        items,
        count: items.length,
        unrated: items.filter(item => !item.rating).length,
      }
    })
    .filter(Boolean)
})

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

function doubanUrl(item) {
  if (!item?.subject_id) return ''
  return `https://movie.douban.com/subject/${item.subject_id}/`
}

function isPending(title) {
  return Boolean(pendingMap[title])
}

function isOpen(group, index) {
  if (searchKeyword.value || filterMode.value !== 'all') return true
  const flag = expanded.value[group.key]
  if (flag !== undefined) return flag
  if (group.key === currentMonth.value) return true
  const hasCurrent = groups.value.some(row => row.key === currentMonth.value)
  return index === 0 && !hasCurrent
}

function toggle(group, index) {
  expanded.value[group.key] = !isOpen(group, index)
}

function toggleUnratedFilter() {
  filterMode.value = filterMode.value === 'unrated' ? 'all' : 'unrated'
}

function starTitle(item, star) {
  const label = RATING_LABELS[star] || `${star} 星`
  if (item.rating === star) return `点击取消评分（当前：${label}）`
  return `${star} 星 · ${label}`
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
      keyword: searchKeyword.value,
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
  if (isPending(item.title)) return
  const nextRating = item.rating === star ? 0 : star
  pendingMap[item.title] = true
  try {
    const data = unwrap(await props.api.post(`${base.value}/rate`, { title: item.title, rating: nextRating }))
    const wasUnrated = !item.rating
    const actualRating = data?.rating ?? nextRating
    item.rating = actualRating
    item.rated_at = data?.rated_at ?? (actualRating ? item.rated_at : null)

    const sourceGroup = groups.value.find(row => row.key === group.key)
    if (wasUnrated && actualRating) {
      if (sourceGroup) sourceGroup.unrated = Math.max(0, (sourceGroup.unrated || 0) - 1)
      unrated.value = Math.max(0, unrated.value - 1)
    } else if (!wasUnrated && !actualRating) {
      if (sourceGroup) sourceGroup.unrated = (sourceGroup.unrated || 0) + 1
      unrated.value += 1
    }

    if (actualRating) {
      notify(`《${item.subject_name}》已打 ${actualRating} 星（${RATING_LABELS[actualRating]}）`)
    } else {
      notify(`《${item.subject_name}》已清除评分`)
    }
  } catch (error) {
    notify(error.message || '打分失败', 'error')
  } finally {
    delete pendingMap[item.title]
  }
}

async function markPlayed(group, item) {
  if (isPending(item.title) || item.status === 'collect') return
  pendingMap[item.title] = true
  try {
    const data = unwrap(await props.api.post(`${base.value}/played`, { title: item.title }))
    item.status = data?.status || 'collect'
    if (data?.timestamp) item.timestamp = data.timestamp
    notify(`《${item.subject_name}》已标记为看过`)
  } catch (error) {
    notify(error.message || '标记看过失败', 'error')
  } finally {
    delete pendingMap[item.title]
  }
}

function hoverValue(item, star) {
  if (isPending(item.title)) return
  hovered.value = { title: item.title, value: star }
}

function activeStars(item) {
  return hovered.value.title === item.title ? hovered.value.value : (item.rating || 0)
}

function hoverLabel(item) {
  if (hovered.value.title === item.title && hovered.value.value) {
    return RATING_LABELS[hovered.value.value]
  }
  return ''
}

let searchTimer = null
watch(keyword, () => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => load(true), 350)
})

onMounted(() => load(true))
</script>

<template>
  <VContainer fluid class="pa-4 pb-16">
    <div class="d-flex flex-wrap align-center ga-2 mb-3">
      <div class="text-h6 mr-1">豆瓣档案</div>
      <VChip
        :color="unrated ? 'warning' : 'success'"
        :variant="filterMode === 'unrated' ? 'flat' : 'tonal'"
        size="small"
        class="filter-chip"
        :title="filterMode === 'unrated' ? '点击显示全部' : '点击筛选待打分条目'"
        @click="toggleUnratedFilter"
      >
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
        style="max-width: 240px; min-width: 160px"
      />
      <VBtn
        icon="mdi-refresh"
        variant="text"
        size="small"
        title="刷新列表"
        :loading="loading"
        @click="load(true)"
      />
    </div>

    <div v-if="groups.length" class="d-flex flex-wrap align-center ga-2 mb-4">
      <VChip
        size="small"
        :variant="filterMode === 'all' ? 'flat' : 'tonal'"
        :color="filterMode === 'all' ? 'primary' : undefined"
        class="filter-chip"
        @click="filterMode = 'all'"
      >
        全部
      </VChip>
      <VChip
        size="small"
        :variant="filterMode === 'do' ? 'flat' : 'tonal'"
        :color="filterMode === 'do' ? 'info' : undefined"
        class="filter-chip"
        @click="filterMode = 'do'"
      >
        在看
      </VChip>
      <VChip
        size="small"
        :variant="filterMode === 'collect' ? 'flat' : 'tonal'"
        :color="filterMode === 'collect' ? 'primary' : undefined"
        class="filter-chip"
        @click="filterMode = 'collect'"
      >
        看过
      </VChip>
      <VChip
        size="small"
        :variant="filterMode === 'unrated' ? 'flat' : 'tonal'"
        :color="filterMode === 'unrated' ? 'warning' : undefined"
        class="filter-chip"
        @click="filterMode = 'unrated'"
      >
        待打分
      </VChip>
    </div>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <div v-if="!loading && !groups.length" class="text-medium-emphasis text-body-2 py-12 text-center">
      <VIcon icon="mdi-movie-open-outline" size="40" class="mb-2 opacity-50" />
      <div>还没记录。看完的剧集或电影会自动出现在这里。</div>
    </div>

    <div v-else-if="!loading && !filteredGroups.length" class="text-medium-emphasis text-body-2 py-10 text-center">
      <VIcon icon="mdi-filter-off-outline" size="32" class="mb-2 opacity-50" />
      <div>当前筛选条件下没有匹配的条目</div>
      <VBtn variant="text" size="small" color="primary" class="mt-2" @click="filterMode = 'all'">
        查看全部
      </VBtn>
    </div>

    <VCard
      v-for="(group, index) in filteredGroups"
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
            <VCard variant="tonal" class="d-flex flex-column h-100 media-card" elevation="0">
              <div class="poster-slot">
                <a
                  v-if="doubanUrl(item)"
                  :href="doubanUrl(item)"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="poster-link"
                  :title="`在豆瓣查看《${item.subject_name}》`"
                >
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
                </a>
                <template v-else>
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
                </template>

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
                  :loading="isPending(item.title)"
                  title="标记为看过"
                  @click.stop="markPlayed(group, item)"
                />
              </div>

              <div class="pa-2 d-flex flex-column flex-grow-1">
                <a
                  v-if="doubanUrl(item)"
                  :href="doubanUrl(item)"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="text-body-2 font-weight-medium title-line title-link"
                  :title="item.subject_name"
                >
                  {{ item.subject_name }}
                </a>
                <div v-else class="text-body-2 font-weight-medium title-line" :title="item.subject_name">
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
                    :class="{ 'star-disabled': isPending(item.title) }"
                    :title="starTitle(item, star)"
                    @mouseenter="hoverValue(item, star)"
                    @mouseleave="hovered = { title: '', value: 0 }"
                    @click="submit(group, item, star)"
                  />
                  <VProgressCircular
                    v-if="isPending(item.title)"
                    indeterminate
                    size="14"
                    width="2"
                    class="ml-1"
                  />
                  <VSpacer />
                  <span v-if="hoverLabel(item)" class="text-caption text-warning rating-hint">
                    {{ hoverLabel(item) }}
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
    <div v-else-if="!loading && groups.length" class="text-caption text-medium-emphasis text-center mt-3">
      已显示全部月份
    </div>

    <VBtn
      icon="mdi-cog"
      color="primary"
      variant="elevated"
      class="fab-settings"
      title="插件设置"
      @click="emit('switch')"
    />

    <VSnackbar v-model="snackbar.show" :color="snackbar.color" :timeout="2400" location="bottom">
      {{ snackbar.text }}
    </VSnackbar>
  </VContainer>
</template>

<style scoped>
.filter-chip {
  cursor: pointer;
}

.month-card {
  overflow: hidden;
}

.month-header {
  cursor: pointer;
  user-select: none;
  transition: background-color 0.15s ease;
}

.month-header:hover {
  background: rgba(var(--v-theme-on-surface), 0.05);
}

.media-card {
  overflow: hidden;
  transition: transform 0.16s ease, box-shadow 0.16s ease;
}

.media-card:hover {
  transform: translateY(-2px);
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.16);
}

.poster-slot {
  position: relative;
  width: 100%;
  aspect-ratio: 2 / 3;
  overflow: hidden;
  background: rgba(var(--v-theme-on-surface), 0.06);
}

.poster-link {
  display: block;
  width: 100%;
  height: 100%;
  color: inherit;
  text-decoration: none;
}

.poster-image {
  width: 100%;
  height: 100%;
}

.poster-badge {
  position: absolute;
  top: 6px;
  left: 6px;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.35);
}

.poster-action {
  position: absolute;
  top: 6px;
  right: 6px;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.35);
}

.title-line {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  line-height: 1.25;
  min-height: 2.5em;
}

.title-link {
  color: inherit;
  text-decoration: none;
}

.title-link:hover {
  text-decoration: underline;
}

.star-row {
  gap: 1px;
  min-height: 20px;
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

.rating-hint {
  white-space: nowrap;
  font-size: 11px;
}

.fab-settings {
  position: fixed;
  right: 24px;
  bottom: 24px;
  z-index: 20;
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.28);
}
</style>
