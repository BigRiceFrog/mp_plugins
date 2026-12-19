import { importShared } from './__federation_fn_import-JrT3xvdd.js';

const _export_sfc = (sfc, props) => {
  const target = sfc.__vccOpts || sfc;
  for (const [key, val] of props) {
    target[key] = val;
  }
  return target;
};

const {createElementVNode:_createElementVNode,toDisplayString:_toDisplayString,createTextVNode:_createTextVNode,resolveComponent:_resolveComponent,withCtx:_withCtx,createVNode:_createVNode,openBlock:_openBlock,createElementBlock:_createElementBlock,createCommentVNode:_createCommentVNode,createBlock:_createBlock,renderList:_renderList,Fragment:_Fragment,withModifiers:_withModifiers,normalizeClass:_normalizeClass} = await importShared('vue');


const _hoisted_1 = { class: "d-flex flex-wrap align-center ga-2 mb-3" };
const _hoisted_2 = {
  key: 0,
  class: "d-flex flex-wrap align-center ga-2 mb-4"
};
const _hoisted_3 = {
  key: 2,
  class: "text-medium-emphasis text-body-2 py-12 text-center"
};
const _hoisted_4 = {
  key: 3,
  class: "text-medium-emphasis text-body-2 py-10 text-center"
};
const _hoisted_5 = ["onClick"];
const _hoisted_6 = { class: "text-subtitle-2 font-weight-medium" };
const _hoisted_7 = {
  key: 1,
  class: "pa-3"
};
const _hoisted_8 = { class: "poster-slot" };
const _hoisted_9 = ["href", "title"];
const _hoisted_10 = { class: "d-flex align-center justify-center fill-height" };
const _hoisted_11 = {
  key: 1,
  class: "d-flex align-center justify-center fill-height"
};
const _hoisted_12 = { class: "d-flex align-center justify-center fill-height" };
const _hoisted_13 = {
  key: 1,
  class: "d-flex align-center justify-center fill-height"
};
const _hoisted_14 = { class: "pa-2 d-flex flex-column flex-grow-1" };
const _hoisted_15 = ["href", "title"];
const _hoisted_16 = ["title"];
const _hoisted_17 = { class: "text-caption text-medium-emphasis mt-1" };
const _hoisted_18 = { class: "d-flex align-center mt-auto pt-2 star-row" };
const _hoisted_19 = {
  key: 1,
  class: "text-caption text-warning rating-hint"
};
const _hoisted_20 = {
  key: 4,
  class: "d-flex justify-center mt-2"
};
const _hoisted_21 = {
  key: 5,
  class: "text-caption text-medium-emphasis text-center mt-3"
};

const {computed,onMounted,reactive,ref,watch} = await importShared('vue');


const MONTHS_PER_PAGE = 6;

const _sfc_main = {
  __name: 'Page',
  props: {
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: 'DouBanWatchLog' },
},
  emits: ['action', 'switch', 'close'],
  setup(__props, { emit: __emit }) {

const props = __props;

const emit = __emit;

const RATING_LABELS = {
  1: '很差',
  2: '较差',
  3: '还行',
  4: '推荐',
  5: '力荐',
};

const base = computed(() => `plugin/${props.pluginId}`);
const groups = ref([]);
const loading = ref(false);
const pendingMap = reactive({});
const keyword = ref('');
const filterMode = ref('all'); // 'all' | 'do' | 'collect' | 'unrated'
const page = ref(1);
const pages = ref(1);
const total = ref(0);
const unrated = ref(0);
const hasMore = ref(false);
const currentMonth = ref('');
const expanded = ref({});
const hovered = ref({ title: '', value: 0 });
const snackbar = ref({ show: false, text: '', color: 'success' });

const searchKeyword = computed(() => String(keyword.value ?? '').trim());

const filteredGroups = computed(() => {
  if (filterMode.value === 'all') return groups.value
  return groups.value
    .map(group => {
      const items = (group.items || []).filter(item => {
        if (filterMode.value === 'unrated') return !item.rating
        if (filterMode.value === 'collect') return item.status === 'collect'
        if (filterMode.value === 'do') return item.status !== 'collect'
        return true
      });
      if (!items.length) return null
      return {
        ...group,
        items,
        count: items.length,
        unrated: items.filter(item => !item.rating).length,
      }
    })
    .filter(Boolean)
});

function unwrap(response) {
  if (response && Object.prototype.hasOwnProperty.call(response, 'success')) {
    if (response.success === false) throw new Error(response.message || '操作失败')
    return response.data
  }
  return response?.data ?? response
}

function notify(text, color = 'success') {
  snackbar.value = { show: true, text, color };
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
  const flag = expanded.value[group.key];
  if (flag !== undefined) return flag
  if (group.key === currentMonth.value) return true
  const hasCurrent = groups.value.some(row => row.key === currentMonth.value);
  return index === 0 && !hasCurrent
}

function toggle(group, index) {
  expanded.value[group.key] = !isOpen(group, index);
}

function toggleUnratedFilter() {
  filterMode.value = filterMode.value === 'unrated' ? 'all' : 'unrated';
}

function starTitle(item, star) {
  const label = RATING_LABELS[star] || `${star} 星`;
  if (item.rating === star) return `点击取消评分（当前：${label}）`
  return `${star} 星 · ${label}`
}

async function load(reset = false) {
  if (reset) {
    page.value = 1;
    groups.value = [];
    expanded.value = {};
  }
  loading.value = true;
  try {
    const params = new URLSearchParams({
      page: String(page.value),
      size: String(MONTHS_PER_PAGE),
      keyword: searchKeyword.value,
    });
    const data = unwrap(await props.api.get(`${base.value}/items?${params.toString()}`));
    const incoming = data?.groups || [];
    groups.value = reset ? incoming : groups.value.concat(incoming);
    total.value = data?.total || 0;
    unrated.value = data?.unrated ?? 0;
    pages.value = data?.pages || 1;
    hasMore.value = Boolean(data?.has_more);
    currentMonth.value = data?.current_month || '';
  } catch (error) {
    notify(error.message || '读取档案列表失败', 'error');
  } finally {
    loading.value = false;
  }
}

function loadMore() {
  if (!hasMore.value || loading.value) return
  page.value += 1;
  load();
}

async function submit(group, item, star) {
  if (isPending(item.title)) return
  const nextRating = item.rating === star ? 0 : star;
  pendingMap[item.title] = true;
  try {
    const data = unwrap(await props.api.post(`${base.value}/rate`, { title: item.title, rating: nextRating }));
    const wasUnrated = !item.rating;
    const actualRating = data?.rating ?? nextRating;
    item.rating = actualRating;
    item.rated_at = data?.rated_at ?? (actualRating ? item.rated_at : null);

    const sourceGroup = groups.value.find(row => row.key === group.key);
    if (wasUnrated && actualRating) {
      if (sourceGroup) sourceGroup.unrated = Math.max(0, (sourceGroup.unrated || 0) - 1);
      unrated.value = Math.max(0, unrated.value - 1);
    } else if (!wasUnrated && !actualRating) {
      if (sourceGroup) sourceGroup.unrated = (sourceGroup.unrated || 0) + 1;
      unrated.value += 1;
    }

    if (actualRating) {
      notify(`《${item.subject_name}》已打 ${actualRating} 星（${RATING_LABELS[actualRating]}）`);
    } else {
      notify(`《${item.subject_name}》已清除评分`);
    }
  } catch (error) {
    notify(error.message || '打分失败', 'error');
  } finally {
    delete pendingMap[item.title];
  }
}

async function markPlayed(group, item) {
  if (isPending(item.title) || item.status === 'collect') return
  pendingMap[item.title] = true;
  try {
    const data = unwrap(await props.api.post(`${base.value}/played`, { title: item.title }));
    item.status = data?.status || 'collect';
    if (data?.timestamp) item.timestamp = data.timestamp;
    notify(`《${item.subject_name}》已标记为看过`);
  } catch (error) {
    notify(error.message || '标记看过失败', 'error');
  } finally {
    delete pendingMap[item.title];
  }
}

function hoverValue(item, star) {
  if (isPending(item.title)) return
  hovered.value = { title: item.title, value: star };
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

let searchTimer = null;
watch(keyword, () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => load(true), 350);
});

onMounted(() => load(true));

return (_ctx, _cache) => {
  const _component_VChip = _resolveComponent("VChip");
  const _component_VSpacer = _resolveComponent("VSpacer");
  const _component_VTextField = _resolveComponent("VTextField");
  const _component_VBtn = _resolveComponent("VBtn");
  const _component_VProgressLinear = _resolveComponent("VProgressLinear");
  const _component_VIcon = _resolveComponent("VIcon");
  const _component_VDivider = _resolveComponent("VDivider");
  const _component_VImg = _resolveComponent("VImg");
  const _component_VProgressCircular = _resolveComponent("VProgressCircular");
  const _component_VCard = _resolveComponent("VCard");
  const _component_VCol = _resolveComponent("VCol");
  const _component_VRow = _resolveComponent("VRow");
  const _component_VSnackbar = _resolveComponent("VSnackbar");
  const _component_VContainer = _resolveComponent("VContainer");

  return (_openBlock(), _createBlock(_component_VContainer, {
    fluid: "",
    class: "pa-4 pb-16"
  }, {
    default: _withCtx(() => [
      _createElementVNode("div", _hoisted_1, [
        _cache[10] || (_cache[10] = _createElementVNode("div", { class: "text-h6 mr-1" }, "豆瓣档案", -1)),
        _createVNode(_component_VChip, {
          color: unrated.value ? 'warning' : 'success',
          variant: filterMode.value === 'unrated' ? 'flat' : 'tonal',
          size: "small",
          class: "filter-chip",
          title: filterMode.value === 'unrated' ? '点击显示全部' : '点击筛选待打分条目',
          onClick: toggleUnratedFilter
        }, {
          default: _withCtx(() => [
            _createTextVNode(_toDisplayString(unrated.value ? `待打分 ${unrated.value}` : '全部已打分'), 1)
          ]),
          _: 1
        }, 8, ["color", "variant", "title"]),
        _createVNode(_component_VChip, {
          variant: "text",
          size: "small",
          class: "text-medium-emphasis"
        }, {
          default: _withCtx(() => [
            _createTextVNode("共 " + _toDisplayString(total.value) + " 部", 1)
          ]),
          _: 1
        }),
        _createVNode(_component_VSpacer),
        _createVNode(_component_VTextField, {
          modelValue: keyword.value,
          "onUpdate:modelValue": _cache[0] || (_cache[0] = $event => ((keyword).value = $event)),
          density: "compact",
          variant: "outlined",
          placeholder: "搜索标题",
          "prepend-inner-icon": "mdi-magnify",
          "hide-details": "",
          clearable: "",
          style: {"max-width":"240px","min-width":"160px"}
        }, null, 8, ["modelValue"]),
        _createVNode(_component_VBtn, {
          icon: "mdi-refresh",
          variant: "text",
          size: "small",
          title: "刷新列表",
          loading: loading.value,
          onClick: _cache[1] || (_cache[1] = $event => (load(true)))
        }, null, 8, ["loading"])
      ]),
      (groups.value.length)
        ? (_openBlock(), _createElementBlock("div", _hoisted_2, [
            _createVNode(_component_VChip, {
              size: "small",
              variant: filterMode.value === 'all' ? 'flat' : 'tonal',
              color: filterMode.value === 'all' ? 'primary' : undefined,
              class: "filter-chip",
              onClick: _cache[2] || (_cache[2] = $event => (filterMode.value = 'all'))
            }, {
              default: _withCtx(() => [...(_cache[11] || (_cache[11] = [
                _createTextVNode(" 全部 ", -1)
              ]))]),
              _: 1
            }, 8, ["variant", "color"]),
            _createVNode(_component_VChip, {
              size: "small",
              variant: filterMode.value === 'do' ? 'flat' : 'tonal',
              color: filterMode.value === 'do' ? 'info' : undefined,
              class: "filter-chip",
              onClick: _cache[3] || (_cache[3] = $event => (filterMode.value = 'do'))
            }, {
              default: _withCtx(() => [...(_cache[12] || (_cache[12] = [
                _createTextVNode(" 在看 ", -1)
              ]))]),
              _: 1
            }, 8, ["variant", "color"]),
            _createVNode(_component_VChip, {
              size: "small",
              variant: filterMode.value === 'collect' ? 'flat' : 'tonal',
              color: filterMode.value === 'collect' ? 'primary' : undefined,
              class: "filter-chip",
              onClick: _cache[4] || (_cache[4] = $event => (filterMode.value = 'collect'))
            }, {
              default: _withCtx(() => [...(_cache[13] || (_cache[13] = [
                _createTextVNode(" 看过 ", -1)
              ]))]),
              _: 1
            }, 8, ["variant", "color"]),
            _createVNode(_component_VChip, {
              size: "small",
              variant: filterMode.value === 'unrated' ? 'flat' : 'tonal',
              color: filterMode.value === 'unrated' ? 'warning' : undefined,
              class: "filter-chip",
              onClick: _cache[5] || (_cache[5] = $event => (filterMode.value = 'unrated'))
            }, {
              default: _withCtx(() => [...(_cache[14] || (_cache[14] = [
                _createTextVNode(" 待打分 ", -1)
              ]))]),
              _: 1
            }, 8, ["variant", "color"])
          ]))
        : _createCommentVNode("", true),
      (loading.value)
        ? (_openBlock(), _createBlock(_component_VProgressLinear, {
            key: 1,
            indeterminate: "",
            color: "primary",
            class: "mb-4"
          }))
        : _createCommentVNode("", true),
      (!loading.value && !groups.value.length)
        ? (_openBlock(), _createElementBlock("div", _hoisted_3, [
            _createVNode(_component_VIcon, {
              icon: "mdi-movie-open-outline",
              size: "40",
              class: "mb-2 opacity-50"
            }),
            _cache[15] || (_cache[15] = _createElementVNode("div", null, "还没记录。看完的剧集或电影会自动出现在这里。", -1))
          ]))
        : (!loading.value && !filteredGroups.value.length)
          ? (_openBlock(), _createElementBlock("div", _hoisted_4, [
              _createVNode(_component_VIcon, {
                icon: "mdi-filter-off-outline",
                size: "32",
                class: "mb-2 opacity-50"
              }),
              _cache[17] || (_cache[17] = _createElementVNode("div", null, "当前筛选条件下没有匹配的条目", -1)),
              _createVNode(_component_VBtn, {
                variant: "text",
                size: "small",
                color: "primary",
                class: "mt-2",
                onClick: _cache[6] || (_cache[6] = $event => (filterMode.value = 'all'))
              }, {
                default: _withCtx(() => [...(_cache[16] || (_cache[16] = [
                  _createTextVNode(" 查看全部 ", -1)
                ]))]),
                _: 1
              })
            ]))
          : _createCommentVNode("", true),
      (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(filteredGroups.value, (group, index) => {
        return (_openBlock(), _createBlock(_component_VCard, {
          key: group.key,
          variant: "outlined",
          class: "mb-3 month-card",
          elevation: "0"
        }, {
          default: _withCtx(() => [
            _createElementVNode("div", {
              class: "month-header d-flex align-center ga-2 px-3 py-2",
              onClick: $event => (toggle(group, index))
            }, [
              _createVNode(_component_VIcon, {
                icon: isOpen(group, index) ? 'mdi-chevron-down' : 'mdi-chevron-right',
                size: "20"
              }, null, 8, ["icon"]),
              _createElementVNode("span", _hoisted_6, _toDisplayString(group.label), 1),
              _createVNode(_component_VChip, {
                size: "x-small",
                variant: "tonal"
              }, {
                default: _withCtx(() => [
                  _createTextVNode(_toDisplayString(group.count) + " 部", 1)
                ]),
                _: 2
              }, 1024),
              (group.unrated)
                ? (_openBlock(), _createBlock(_component_VChip, {
                    key: 0,
                    size: "x-small",
                    color: "warning",
                    variant: "tonal"
                  }, {
                    default: _withCtx(() => [
                      _createTextVNode(" 待打分 " + _toDisplayString(group.unrated), 1)
                    ]),
                    _: 2
                  }, 1024))
                : _createCommentVNode("", true)
            ], 8, _hoisted_5),
            (isOpen(group, index))
              ? (_openBlock(), _createBlock(_component_VDivider, { key: 0 }))
              : _createCommentVNode("", true),
            (isOpen(group, index))
              ? (_openBlock(), _createElementBlock("div", _hoisted_7, [
                  _createVNode(_component_VRow, { dense: "" }, {
                    default: _withCtx(() => [
                      (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(group.items, (item) => {
                        return (_openBlock(), _createBlock(_component_VCol, {
                          key: item.title,
                          cols: "6",
                          sm: "4",
                          md: "3",
                          lg: "2"
                        }, {
                          default: _withCtx(() => [
                            _createVNode(_component_VCard, {
                              variant: "tonal",
                              class: "d-flex flex-column h-100 media-card",
                              elevation: "0"
                            }, {
                              default: _withCtx(() => [
                                _createElementVNode("div", _hoisted_8, [
                                  (doubanUrl(item))
                                    ? (_openBlock(), _createElementBlock("a", {
                                        key: 0,
                                        href: doubanUrl(item),
                                        target: "_blank",
                                        rel: "noopener noreferrer",
                                        class: "poster-link",
                                        title: `在豆瓣查看《${item.subject_name}》`
                                      }, [
                                        (item.poster)
                                          ? (_openBlock(), _createBlock(_component_VImg, {
                                              key: 0,
                                              src: item.poster,
                                              "aspect-ratio": "2/3",
                                              cover: "",
                                              class: "poster-image"
                                            }, {
                                              placeholder: _withCtx(() => [
                                                _createElementVNode("div", _hoisted_10, [
                                                  _createVNode(_component_VIcon, {
                                                    icon: "mdi-image-outline",
                                                    size: "28"
                                                  })
                                                ])
                                              ]),
                                              _: 1
                                            }, 8, ["src"]))
                                          : (_openBlock(), _createElementBlock("div", _hoisted_11, [
                                              _createVNode(_component_VIcon, {
                                                icon: "mdi-filmstrip-box-multiple",
                                                size: "28"
                                              })
                                            ]))
                                      ], 8, _hoisted_9))
                                    : (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
                                        (item.poster)
                                          ? (_openBlock(), _createBlock(_component_VImg, {
                                              key: 0,
                                              src: item.poster,
                                              "aspect-ratio": "2/3",
                                              cover: "",
                                              class: "poster-image"
                                            }, {
                                              placeholder: _withCtx(() => [
                                                _createElementVNode("div", _hoisted_12, [
                                                  _createVNode(_component_VIcon, {
                                                    icon: "mdi-image-outline",
                                                    size: "28"
                                                  })
                                                ])
                                              ]),
                                              _: 1
                                            }, 8, ["src"]))
                                          : (_openBlock(), _createElementBlock("div", _hoisted_13, [
                                              _createVNode(_component_VIcon, {
                                                icon: "mdi-filmstrip-box-multiple",
                                                size: "28"
                                              })
                                            ]))
                                      ], 64)),
                                  _createVNode(_component_VChip, {
                                    color: statusColor(item.status),
                                    size: "x-small",
                                    variant: "flat",
                                    class: "poster-badge"
                                  }, {
                                    default: _withCtx(() => [
                                      _createTextVNode(_toDisplayString(statusText(item.status)), 1)
                                    ]),
                                    _: 2
                                  }, 1032, ["color"]),
                                  (item.status !== 'collect')
                                    ? (_openBlock(), _createBlock(_component_VBtn, {
                                        key: 2,
                                        icon: "mdi-check-bold",
                                        size: "x-small",
                                        color: "success",
                                        variant: "flat",
                                        class: "poster-action",
                                        loading: isPending(item.title),
                                        title: "标记为看过",
                                        onClick: _withModifiers($event => (markPlayed(group, item)), ["stop"])
                                      }, null, 8, ["loading", "onClick"]))
                                    : _createCommentVNode("", true)
                                ]),
                                _createElementVNode("div", _hoisted_14, [
                                  (doubanUrl(item))
                                    ? (_openBlock(), _createElementBlock("a", {
                                        key: 0,
                                        href: doubanUrl(item),
                                        target: "_blank",
                                        rel: "noopener noreferrer",
                                        class: "text-body-2 font-weight-medium title-line title-link",
                                        title: item.subject_name
                                      }, _toDisplayString(item.subject_name), 9, _hoisted_15))
                                    : (_openBlock(), _createElementBlock("div", {
                                        key: 1,
                                        class: "text-body-2 font-weight-medium title-line",
                                        title: item.subject_name
                                      }, _toDisplayString(item.subject_name), 9, _hoisted_16)),
                                  _createElementVNode("div", _hoisted_17, [
                                    _createTextVNode(_toDisplayString(item.type), 1),
                                    (shortDate(item.timestamp))
                                      ? (_openBlock(), _createElementBlock(_Fragment, { key: 0 }, [
                                          _createTextVNode(" · " + _toDisplayString(shortDate(item.timestamp)), 1)
                                        ], 64))
                                      : _createCommentVNode("", true)
                                  ]),
                                  _createElementVNode("div", _hoisted_18, [
                                    (_openBlock(), _createElementBlock(_Fragment, null, _renderList(5, (star) => {
                                      return _createVNode(_component_VIcon, {
                                        key: star,
                                        icon: star <= activeStars(item) ? 'mdi-star' : 'mdi-star-outline',
                                        color: star <= activeStars(item) ? 'warning' : undefined,
                                        size: "18",
                                        class: _normalizeClass(["star-icon", { 'star-disabled': isPending(item.title) }]),
                                        title: starTitle(item, star),
                                        onMouseenter: $event => (hoverValue(item, star)),
                                        onMouseleave: _cache[7] || (_cache[7] = $event => (hovered.value = { title: '', value: 0 })),
                                        onClick: $event => (submit(group, item, star))
                                      }, null, 8, ["icon", "color", "class", "title", "onMouseenter", "onClick"])
                                    }), 64)),
                                    (isPending(item.title))
                                      ? (_openBlock(), _createBlock(_component_VProgressCircular, {
                                          key: 0,
                                          indeterminate: "",
                                          size: "14",
                                          width: "2",
                                          class: "ml-1"
                                        }))
                                      : _createCommentVNode("", true),
                                    _createVNode(_component_VSpacer),
                                    (hoverLabel(item))
                                      ? (_openBlock(), _createElementBlock("span", _hoisted_19, _toDisplayString(hoverLabel(item)), 1))
                                      : _createCommentVNode("", true)
                                  ])
                                ])
                              ]),
                              _: 2
                            }, 1024)
                          ]),
                          _: 2
                        }, 1024))
                      }), 128))
                    ]),
                    _: 2
                  }, 1024)
                ]))
              : _createCommentVNode("", true)
          ]),
          _: 2
        }, 1024))
      }), 128)),
      (hasMore.value)
        ? (_openBlock(), _createElementBlock("div", _hoisted_20, [
            _createVNode(_component_VBtn, {
              variant: "tonal",
              size: "small",
              loading: loading.value,
              onClick: loadMore
            }, {
              default: _withCtx(() => [...(_cache[18] || (_cache[18] = [
                _createTextVNode(" 加载更早的月份 ", -1)
              ]))]),
              _: 1
            }, 8, ["loading"])
          ]))
        : (!loading.value && groups.value.length)
          ? (_openBlock(), _createElementBlock("div", _hoisted_21, " 已显示全部月份 "))
          : _createCommentVNode("", true),
      _createVNode(_component_VBtn, {
        icon: "mdi-cog",
        color: "primary",
        variant: "elevated",
        class: "fab-settings",
        title: "插件设置",
        onClick: _cache[8] || (_cache[8] = $event => (emit('switch')))
      }),
      _createVNode(_component_VSnackbar, {
        modelValue: snackbar.value.show,
        "onUpdate:modelValue": _cache[9] || (_cache[9] = $event => ((snackbar.value.show) = $event)),
        color: snackbar.value.color,
        timeout: 2400,
        location: "bottom"
      }, {
        default: _withCtx(() => [
          _createTextVNode(_toDisplayString(snackbar.value.text), 1)
        ]),
        _: 1
      }, 8, ["modelValue", "color"])
    ]),
    _: 1
  }))
}
}

};
const Page = /*#__PURE__*/_export_sfc(_sfc_main, [['__scopeId',"data-v-11765976"]]);

export { Page as default };
