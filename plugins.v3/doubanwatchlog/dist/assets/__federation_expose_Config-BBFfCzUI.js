import { importShared } from './__federation_fn_import-JrT3xvdd.js';

const {createElementVNode:_createElementVNode,resolveComponent:_resolveComponent,createVNode:_createVNode,withCtx:_withCtx,createTextVNode:_createTextVNode,openBlock:_openBlock,createElementBlock:_createElementBlock} = await importShared('vue');


const _hoisted_1 = { class: "pa-2" };
const _hoisted_2 = { class: "d-flex justify-end ga-2 mt-4" };

const {onMounted,reactive,ref} = await importShared('vue');



const _sfc_main = {
  __name: 'Config',
  props: {
  initialConfig: { type: Object, default: () => ({}) },
},
  emits: ['save', 'close'],
  setup(__props, { emit: __emit }) {

const props = __props;

const emit = __emit;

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
};

const local = reactive({ ...defaults });
const showCookie = ref(false);

onMounted(() => {
  const incoming = props.initialConfig;
  if (incoming && typeof incoming === 'object') {
    Object.keys(defaults).forEach(key => {
      if (incoming[key] !== undefined) local[key] = incoming[key];
    });
  }
});

function clampInt(value, fallback, min, max) {
  const parsed = Math.round(Number(value));
  if (!Number.isFinite(parsed)) return fallback
  if (max !== undefined) return Math.min(max, Math.max(min, parsed))
  return Math.max(min, parsed)
}

function save() {
  const payload = JSON.parse(JSON.stringify(local));
  payload.threshold = clampInt(payload.threshold, defaults.threshold, 1, 100);
  payload.movie_watch_min_minutes = clampInt(payload.movie_watch_min_minutes, defaults.movie_watch_min_minutes, 0, 600);
  payload.wishlist_days = clampInt(payload.wishlist_days, defaults.wishlist_days, 1, 90);
  payload.pc_month = clampInt(payload.pc_month, defaults.pc_month, 2);
  payload.pc_num = clampInt(payload.pc_num, defaults.pc_num, 1);
  payload.mobile_month = clampInt(payload.mobile_month, defaults.mobile_month, 2);
  payload.mobile_num = clampInt(payload.mobile_num, defaults.mobile_num, 1);
  payload.wishlist_cron = String(payload.wishlist_cron || '').trim() || defaults.wishlist_cron;
  emit('save', payload);
}

return (_ctx, _cache) => {
  const _component_VSwitch = _resolveComponent("VSwitch");
  const _component_VCol = _resolveComponent("VCol");
  const _component_VRow = _resolveComponent("VRow");
  const _component_VTextField = _resolveComponent("VTextField");
  const _component_VDivider = _resolveComponent("VDivider");
  const _component_VAlert = _resolveComponent("VAlert");
  const _component_VBtn = _resolveComponent("VBtn");

  return (_openBlock(), _createElementBlock("div", _hoisted_1, [
    _cache[21] || (_cache[21] = _createElementVNode("div", { class: "text-subtitle-2 font-weight-medium mb-2" }, "基础与同步规则", -1)),
    _createVNode(_component_VRow, { dense: "" }, {
      default: _withCtx(() => [
        _createVNode(_component_VCol, {
          cols: "12",
          md: "4"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VSwitch, {
              modelValue: local.enable,
              "onUpdate:modelValue": _cache[0] || (_cache[0] = $event => ((local.enable) = $event)),
              label: "启用插件",
              color: "primary",
              "hide-details": "",
              density: "comfortable"
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "4"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VSwitch, {
              modelValue: local.private,
              "onUpdate:modelValue": _cache[1] || (_cache[1] = $event => ((local.private) = $event)),
              label: "仅自己可见",
              color: "primary",
              "hide-details": "",
              density: "comfortable"
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "4"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VSwitch, {
              modelValue: local.first,
              "onUpdate:modelValue": _cache[2] || (_cache[2] = $event => ((local.first) = $event)),
              label: "第一集标记为在看",
              color: "primary",
              "hide-details": "",
              density: "comfortable"
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        })
      ]),
      _: 1
    }),
    _createVNode(_component_VRow, {
      dense: "",
      class: "mt-2"
    }, {
      default: _withCtx(() => [
        _createVNode(_component_VCol, {
          cols: "12",
          md: "4"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.threshold,
              "onUpdate:modelValue": _cache[3] || (_cache[3] = $event => ((local.threshold) = $event)),
              label: "看完进度阈值",
              suffix: "%",
              min: "1",
              max: "100",
              density: "compact",
              variant: "outlined",
              type: "number",
              hint: "默认 80%，用于第 1 集、最后一集与电影判定",
              "persistent-hint": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "4"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.movie_watch_min_minutes,
              "onUpdate:modelValue": _cache[4] || (_cache[4] = $event => ((local.movie_watch_min_minutes) = $event)),
              label: "电影标记在看最小时长",
              suffix: "分钟",
              min: "0",
              max: "600",
              density: "compact",
              variant: "outlined",
              type: "number",
              hint: "默认 30 分钟，0 表示不限制；仅影响「在看」，不影响「看过」",
              "persistent-hint": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "4"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.user,
              "onUpdate:modelValue": _cache[5] || (_cache[5] = $event => ((local.user) = $event)),
              label: "媒体库用户名",
              placeholder: "留空不限制",
              density: "compact",
              variant: "outlined",
              hint: "多个关键词以英文逗号分隔",
              "persistent-hint": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "4"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.exclude,
              "onUpdate:modelValue": _cache[6] || (_cache[6] = $event => ((local.exclude) = $event)),
              label: "媒体路径排除关键词",
              placeholder: "例如：纪录片,演唱会",
              density: "compact",
              variant: "outlined",
              hint: "多个关键词以英文逗号分隔",
              "persistent-hint": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        })
      ]),
      _: 1
    }),
    _createVNode(_component_VDivider, { class: "my-4" }),
    _cache[22] || (_cache[22] = _createElementVNode("div", { class: "text-subtitle-2 font-weight-medium mb-2" }, "豆瓣账号", -1)),
    _createVNode(_component_VRow, { dense: "" }, {
      default: _withCtx(() => [
        _createVNode(_component_VCol, { cols: "12" }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.cookie,
              "onUpdate:modelValue": _cache[7] || (_cache[7] = $event => ((local.cookie) = $event)),
              label: "豆瓣 Cookie",
              placeholder: "留空则每次从 CookieCloud 获取",
              type: showCookie.value ? 'text' : 'password',
              "append-inner-icon": showCookie.value ? 'mdi-eye-off' : 'mdi-eye',
              density: "compact",
              variant: "outlined",
              hint: "推荐留空并使用 CookieCloud 自动同步",
              "persistent-hint": "",
              "onClick:appendInner": _cache[8] || (_cache[8] = $event => (showCookie.value = !showCookie.value))
            }, null, 8, ["modelValue", "type", "append-inner-icon"])
          ]),
          _: 1
        })
      ]),
      _: 1
    }),
    _createVNode(_component_VDivider, { class: "my-4" }),
    _cache[23] || (_cache[23] = _createElementVNode("div", { class: "text-subtitle-2 font-weight-medium mb-2" }, "豆瓣想看自动订阅", -1)),
    _createVNode(_component_VRow, { dense: "" }, {
      default: _withCtx(() => [
        _createVNode(_component_VCol, {
          cols: "12",
          md: "4"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VSwitch, {
              modelValue: local.wishlist_enabled,
              "onUpdate:modelValue": _cache[9] || (_cache[9] = $event => ((local.wishlist_enabled) = $event)),
              label: "启用豆瓣想看自动订阅",
              color: "primary",
              "hide-details": "",
              density: "comfortable"
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "4"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VSwitch, {
              modelValue: local.wishlist_onlyonce,
              "onUpdate:modelValue": _cache[10] || (_cache[10] = $event => ((local.wishlist_onlyonce) = $event)),
              label: "保存后立即同步一次",
              color: "primary",
              "hide-details": "",
              density: "comfortable",
              disabled: !local.wishlist_enabled
            }, null, 8, ["modelValue", "disabled"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "4"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.wishlist_days,
              "onUpdate:modelValue": _cache[11] || (_cache[11] = $event => ((local.wishlist_days) = $event)),
              label: "首次同步回溯天数",
              suffix: "天",
              type: "number",
              min: "1",
              max: "90",
              density: "compact",
              variant: "outlined",
              disabled: !local.wishlist_enabled,
              hint: "范围 1–90 天",
              "persistent-hint": ""
            }, null, 8, ["modelValue", "disabled"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "8",
          class: "mt-2"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.wishlist_users,
              "onUpdate:modelValue": _cache[12] || (_cache[12] = $event => ((local.wishlist_users) = $event)),
              label: "豆瓣用户 ID",
              placeholder: "个人主页 URL 中的数字 ID，多个用英文逗号分隔",
              density: "compact",
              variant: "outlined",
              disabled: !local.wishlist_enabled,
              hint: "读取豆瓣公开 RSS，无需 Cookie",
              "persistent-hint": ""
            }, null, 8, ["modelValue", "disabled"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "4",
          class: "mt-2"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.wishlist_cron,
              "onUpdate:modelValue": _cache[13] || (_cache[13] = $event => ((local.wishlist_cron) = $event)),
              label: "定时同步 Cron 表达式",
              placeholder: "0 */6 * * *",
              density: "compact",
              variant: "outlined",
              disabled: !local.wishlist_enabled,
              hint: "5 段 Cron，默认每 6 小时整点",
              "persistent-hint": ""
            }, null, 8, ["modelValue", "disabled"])
          ]),
          _: 1
        })
      ]),
      _: 1
    }),
    _createVNode(_component_VDivider, { class: "my-4" }),
    _cache[24] || (_cache[24] = _createElementVNode("div", { class: "text-subtitle-2 font-weight-medium mb-2" }, "首页看板显示", -1)),
    _createVNode(_component_VRow, { dense: "" }, {
      default: _withCtx(() => [
        _createVNode(_component_VCol, {
          cols: "12",
          md: "3"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.pc_month,
              "onUpdate:modelValue": _cache[14] || (_cache[14] = $event => ((local.pc_month) = $event)),
              label: "大屏幕显示月份数",
              suffix: "个月",
              min: "2",
              density: "compact",
              variant: "outlined",
              type: "number",
              hint: "默认 3 个月，最少 2",
              "persistent-hint": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "3"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.pc_num,
              "onUpdate:modelValue": _cache[15] || (_cache[15] = $event => ((local.pc_num) = $event)),
              label: "大屏幕每月上限",
              suffix: "部",
              min: "1",
              density: "compact",
              variant: "outlined",
              type: "number",
              hint: "默认 50 部",
              "persistent-hint": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "3"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.mobile_month,
              "onUpdate:modelValue": _cache[16] || (_cache[16] = $event => ((local.mobile_month) = $event)),
              label: "小屏幕显示月份数",
              suffix: "个月",
              min: "2",
              density: "compact",
              variant: "outlined",
              type: "number",
              hint: "默认 2 个月，最少 2",
              "persistent-hint": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "3"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.mobile_num,
              "onUpdate:modelValue": _cache[17] || (_cache[17] = $event => ((local.mobile_num) = $event)),
              label: "小屏幕每月上限",
              suffix: "部",
              min: "1",
              density: "compact",
              variant: "outlined",
              type: "number",
              hint: "默认 15 部",
              "persistent-hint": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        })
      ]),
      _: 1
    }),
    _createVNode(_component_VAlert, {
      type: "info",
      variant: "tonal",
      density: "compact",
      class: "mt-4",
      text: "判定规则：剧集第 1 集进度达阈值、第 2 集起起播记「在看」，最后一集达阈值记「看过」；电影起播记「在看」，达阈值或标记已播放记「看过」；已看过二刷不降级。Jellyfin 进度判定需在 Webhook 勾选 Playback Progress；Emby 无进度事件，将在暂停/停止时补记。想看同步按豆瓣 ID 去重，TMDB 映射疑似空壳时会自动尝试匹配母剧和季号。"
    }),
    _createElementVNode("div", _hoisted_2, [
      _createVNode(_component_VBtn, {
        variant: "text",
        onClick: _cache[18] || (_cache[18] = $event => (emit('close')))
      }, {
        default: _withCtx(() => [...(_cache[19] || (_cache[19] = [
          _createTextVNode("取消", -1)
        ]))]),
        _: 1
      }),
      _createVNode(_component_VBtn, {
        color: "primary",
        onClick: save
      }, {
        default: _withCtx(() => [...(_cache[20] || (_cache[20] = [
          _createTextVNode("保存", -1)
        ]))]),
        _: 1
      })
    ])
  ]))
}
}

};

export { _sfc_main as default };
