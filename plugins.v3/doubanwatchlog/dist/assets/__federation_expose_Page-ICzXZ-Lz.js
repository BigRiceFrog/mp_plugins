import { importShared } from './__federation_fn_import-JrT3xvdd.js';

const _export_sfc = (sfc, props) => {
  const target = sfc.__vccOpts || sfc;
  for (const [key, val] of props) {
    target[key] = val;
  }
  return target;
};

const {createElementVNode:_createElementVNode,toDisplayString:_toDisplayString,createTextVNode:_createTextVNode,resolveComponent:_resolveComponent,withCtx:_withCtx,createVNode:_createVNode,renderList:_renderList,Fragment:_Fragment,openBlock:_openBlock,createElementBlock:_createElementBlock,createCommentVNode:_createCommentVNode,createBlock:_createBlock,withModifiers:_withModifiers,normalizeClass:_normalizeClass} = await importShared('vue');


const _hoisted_1 = { class: "d-flex flex-wrap align-center ga-3 mb-4" };
const _hoisted_2 = { key: 0 };
const _hoisted_3 = {
  key: 2,
  class: "text-medium-emphasis text-body-2 py-10 text-center"
};
const _hoisted_4 = ["onClick"];
const _hoisted_5 = { class: "text-subtitle-2 font-weight-medium" };
const _hoisted_6 = {
  key: 1,
  class: "pa-3"
};
const _hoisted_7 = { class: "poster-slot" };
const _hoisted_8 = { class: "d-flex align-center justify-center fill-height" };
const _hoisted_9 = {
  key: 1,
  class: "d-flex align-center justify-center fill-height"
};
const _hoisted_10 = { class: "pa-2 d-flex flex-column flex-grow-1" };
const _hoisted_11 = ["title"];
const _hoisted_12 = { class: "text-caption text-medium-emphasis mt-1" };
const _hoisted_13 = { class: "d-flex align-center mt-auto pt-2 star-row" };
const _hoisted_14 = {
  key: 1,
  class: "text-caption text-medium-emphasis"
};
const _hoisted_15 = {
  key: 3,
  class: "d-flex justify-center mt-2"
};

const {computed,onMounted,ref,watch} = await importShared('vue');


const MONTHS_PER_PAGE = 6;


const _sfc_main = {
  __name: 'Page',
  props: {
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: 'DouBanWatchLog' },
},
  setup(__props) {

const props = __props;

const base = computed(() => `plugin/${props.pluginId}`);
const groups = ref([]);
const wishlistHistory = ref([]);
const loading = ref(false);
const pending = ref('');
const keyword = ref('');
const page = ref(1);
const pages = ref(1);
const total = ref(0);
const unrated = ref(0);
const hasMore = ref(false);
const currentMonth = ref('');
const expanded = ref({});
const hovered = ref({ title: '', value: 0 });
const snackbar = ref({ show: false, text: '', color: 'success' });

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

function isOpen(group, index) {
  if (keyword.value.trim()) return true
  const flag = expanded.value[group.key];
  if (flag !== undefined) return flag
  if (group.key === currentMonth.value) return true
  const hasCurrent = groups.value.some(row => row.key === currentMonth.value);
  return index === 0 && !hasCurrent
}

function toggle(group, index) {
  expanded.value[group.key] = !isOpen(group, index);
}

async function loadWishlistHistory() {
  try {
    const data = unwrap(await props.api.get(base.value + '/wishlist-history'));
    wishlistHistory.value = data?.items || [];
  } catch (error) {
    // 想看记录不可用时不影响档案页。
  }
}

function refreshAll() {
  load(true);
  loadWishlistHistory();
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
      keyword: keyword.value.trim(),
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
  if (pending.value) return
  pending.value = item.title;
  try {
    const data = unwrap(await props.api.post(`${base.value}/rate`, { title: item.title, rating: star }));
    const wasUnrated = !item.rating;
    item.rating = data?.rating ?? star;
    item.rated_at = data?.rated_at || item.rated_at;
    if (wasUnrated && item.rating) {
      group.unrated = Math.max(0, (group.unrated || 0) - 1);
      unrated.value = Math.max(0, unrated.value - 1);
    }
    notify(`《${item.subject_name}》已打 ${star} 星`);
  } catch (error) {
    notify(error.message || '打分失败', 'error');
  } finally {
    pending.value = '';
  }
}

async function markPlayed(group, item) {
  if (pending.value || item.status === 'collect') return
  pending.value = item.title;
  try {
    await props.api.post(`${base.value}/played`, { title: item.title });
    item.status = 'collect';
    notify(`《${item.subject_name}》已标记为看过`);
  } catch (error) {
    notify(error.message || '标记看过失败', 'error');
  } finally {
    pending.value = '';
  }
}

function hoverValue(item, star) {
  if (pending.value === item.title) return 0
  hovered.value = { title: item.title, value: star };
}

function activeStars(item) {
  return hovered.value.title === item.title ? hovered.value.value : (item.rating || 0)
}

let searchTimer = null;
watch(keyword, () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => load(true), 350);
});

onMounted(() => { load(true); loadWishlistHistory(); });

return (_ctx, _cache) => {
  const _component_VChip = _resolveComponent("VChip");
  const _component_VSpacer = _resolveComponent("VSpacer");
  const _component_VTextField = _resolveComponent("VTextField");
  const _component_VBtn = _resolveComponent("VBtn");
  const _component_VCardTitle = _resolveComponent("VCardTitle");
  const _component_VDivider = _resolveComponent("VDivider");
  const _component_VListItemTitle = _resolveComponent("VListItemTitle");
  const _component_VListItemSubtitle = _resolveComponent("VListItemSubtitle");
  const _component_VListItem = _resolveComponent("VListItem");
  const _component_VList = _resolveComponent("VList");
  const _component_VCard = _resolveComponent("VCard");
  const _component_VProgressLinear = _resolveComponent("VProgressLinear");
  const _component_VIcon = _resolveComponent("VIcon");
  const _component_VImg = _resolveComponent("VImg");
  const _component_VProgressCircular = _resolveComponent("VProgressCircular");
  const _component_VCol = _resolveComponent("VCol");
  const _component_VRow = _resolveComponent("VRow");
  const _component_VSnackbar = _resolveComponent("VSnackbar");
  const _component_VContainer = _resolveComponent("VContainer");

  return (_openBlock(), _createBlock(_component_VContainer, {
    fluid: "",
    class: "pa-4"
  }, {
    default: _withCtx(() => [
      _createElementVNode("div", _hoisted_1, [
        _cache[3] || (_cache[3] = _createElementVNode("div", { class: "text-h6" }, "豆瓣档案", -1)),
        _createVNode(_component_VChip, {
          color: unrated.value ? 'warning' : 'success',
          variant: "tonal",
          size: "small"
        }, {
          default: _withCtx(() => [
            _createTextVNode(_toDisplayString(unrated.value ? `待打分 ${unrated.value}` : '全部已打分'), 1)
          ]),
          _: 1
        }, 8, ["color"]),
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
          style: {"max-width":"240px"}
        }, null, 8, ["modelValue"]),
        _createVNode(_component_VBtn, {
          icon: "mdi-refresh",
          variant: "text",
          size: "small",
          loading: loading.value,
          onClick: refreshAll
        }, null, 8, ["loading"])
      ]),
      (wishlistHistory.value.length)
        ? (_openBlock(), _createBlock(_component_VCard, {
            key: 0,
            variant: "outlined",
            class: "mb-4",
            elevation: "0"
          }, {
            default: _withCtx(() => [
              _createVNode(_component_VCardTitle, { class: "text-subtitle-2" }, {
                default: _withCtx(() => [...(_cache[4] || (_cache[4] = [
                  _createTextVNode("豆瓣想看同步记录", -1)
                ]))]),
                _: 1
              }),
              _createVNode(_component_VDivider),
              _createVNode(_component_VList, {
                density: "compact",
                class: "py-0"
              }, {
                default: _withCtx(() => [
                  (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(wishlistHistory.value.slice(0, 8), (row) => {
                    return (_openBlock(), _createBlock(_component_VListItem, {
                      key: row.douban_id
                    }, {
                      default: _withCtx(() => [
                        _createVNode(_component_VListItemTitle, null, {
                          default: _withCtx(() => [
                            _createTextVNode(_toDisplayString(row.title), 1)
                          ]),
                          _: 2
                        }, 1024),
                        _createVNode(_component_VListItemSubtitle, null, {
                          default: _withCtx(() => [
                            _createTextVNode(_toDisplayString(row.action === 'subscribe' ? '已订阅 TMDB ' + row.tmdbid + (row.season ? ' S' + String(row.season).padStart(2, '0') : '') : row.action === 'exist' ? '媒体库已存在' : '待处理') + " ", 1),
                            (row.error)
                              ? (_openBlock(), _createElementBlock("span", _hoisted_2, " · " + _toDisplayString(row.error), 1))
                              : _createCommentVNode("", true)
                          ]),
                          _: 2
                        }, 1024)
                      ]),
                      _: 2
                    }, 1024))
                  }), 128))
                ]),
                _: 1
              })
            ]),
            _: 1
          }))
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
        ? (_openBlock(), _createElementBlock("div", _hoisted_3, " 还没记录。看完的剧集或电影会自动出现在这里。 "))
        : _createCommentVNode("", true),
      (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(groups.value, (group, index) => {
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
              _createElementVNode("span", _hoisted_5, _toDisplayString(group.label), 1),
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
            ], 8, _hoisted_4),
            (isOpen(group, index))
              ? (_openBlock(), _createBlock(_component_VDivider, { key: 0 }))
              : _createCommentVNode("", true),
            (isOpen(group, index))
              ? (_openBlock(), _createElementBlock("div", _hoisted_6, [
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
                              class: "d-flex flex-column h-100",
                              elevation: "0"
                            }, {
                              default: _withCtx(() => [
                                _createElementVNode("div", _hoisted_7, [
                                  (item.poster)
                                    ? (_openBlock(), _createBlock(_component_VImg, {
                                        key: 0,
                                        src: item.poster,
                                        "aspect-ratio": "2/3",
                                        cover: "",
                                        class: "poster-image"
                                      }, {
                                        placeholder: _withCtx(() => [
                                          _createElementVNode("div", _hoisted_8, [
                                            _createVNode(_component_VIcon, {
                                              icon: "mdi-image-outline",
                                              size: "28"
                                            })
                                          ])
                                        ]),
                                        _: 1
                                      }, 8, ["src"]))
                                    : (_openBlock(), _createElementBlock("div", _hoisted_9, [
                                        _createVNode(_component_VIcon, {
                                          icon: "mdi-filmstrip-box-multiple",
                                          size: "28"
                                        })
                                      ])),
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
                                        loading: pending.value === item.title,
                                        title: "标记为看过",
                                        onClick: _withModifiers($event => (markPlayed(group, item)), ["stop"])
                                      }, null, 8, ["loading", "onClick"]))
                                    : _createCommentVNode("", true)
                                ]),
                                _createElementVNode("div", _hoisted_10, [
                                  _createElementVNode("div", {
                                    class: "text-body-2 font-weight-medium title-line",
                                    title: item.subject_name
                                  }, _toDisplayString(item.subject_name), 9, _hoisted_11),
                                  _createElementVNode("div", _hoisted_12, [
                                    _createTextVNode(_toDisplayString(item.type), 1),
                                    (shortDate(item.timestamp))
                                      ? (_openBlock(), _createElementBlock(_Fragment, { key: 0 }, [
                                          _createTextVNode(" · " + _toDisplayString(shortDate(item.timestamp)), 1)
                                        ], 64))
                                      : _createCommentVNode("", true)
                                  ]),
                                  _createElementVNode("div", _hoisted_13, [
                                    (_openBlock(), _createElementBlock(_Fragment, null, _renderList(5, (star) => {
                                      return _createVNode(_component_VIcon, {
                                        key: star,
                                        icon: star <= activeStars(item) ? 'mdi-star' : 'mdi-star-outline',
                                        color: star <= activeStars(item) ? 'warning' : undefined,
                                        size: "18",
                                        class: _normalizeClass(["star-icon", { 'star-disabled': pending.value === item.title }]),
                                        onMouseenter: $event => (hoverValue(item, star)),
                                        onMouseleave: _cache[1] || (_cache[1] = $event => (hovered.value = { title: '', value: 0 })),
                                        onClick: $event => (submit(group, item, star))
                                      }, null, 8, ["icon", "color", "class", "onMouseenter", "onClick"])
                                    }), 64)),
                                    (pending.value === item.title)
                                      ? (_openBlock(), _createBlock(_component_VProgressCircular, {
                                          key: 0,
                                          indeterminate: "",
                                          size: "14",
                                          width: "2",
                                          class: "ml-1"
                                        }))
                                      : _createCommentVNode("", true),
                                    _createVNode(_component_VSpacer),
                                    (item.rating)
                                      ? (_openBlock(), _createElementBlock("span", _hoisted_14, " 已评 "))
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
        ? (_openBlock(), _createElementBlock("div", _hoisted_15, [
            _createVNode(_component_VBtn, {
              variant: "tonal",
              size: "small",
              loading: loading.value,
              onClick: loadMore
            }, {
              default: _withCtx(() => [...(_cache[5] || (_cache[5] = [
                _createTextVNode(" 加载更早的月份 ", -1)
              ]))]),
              _: 1
            }, 8, ["loading"])
          ]))
        : _createCommentVNode("", true),
      _createVNode(_component_VSnackbar, {
        modelValue: snackbar.value.show,
        "onUpdate:modelValue": _cache[2] || (_cache[2] = $event => ((snackbar.value.show) = $event)),
        color: snackbar.value.color,
        timeout: "2400",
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
const Page = /*#__PURE__*/_export_sfc(_sfc_main, [['__scopeId',"data-v-4e2d6082"]]);

export { Page as default };
