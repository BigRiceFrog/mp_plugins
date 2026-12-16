import { importShared } from './__federation_fn_import-JrT3xvdd.js';

const {resolveComponent:_resolveComponent,createVNode:_createVNode,withCtx:_withCtx,createTextVNode:_createTextVNode,createElementVNode:_createElementVNode,openBlock:_openBlock,createElementBlock:_createElementBlock} = await importShared('vue');


const _hoisted_1 = { class: "pa-2" };
const _hoisted_2 = { class: "d-flex justify-end ga-2 mt-4" };

const {onMounted,reactive} = await importShared('vue');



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
};

const local = reactive({ ...defaults });

onMounted(() => {
  const incoming = props.initialConfig;
  if (incoming && typeof incoming === 'object') {
    Object.keys(defaults).forEach(key => {
      if (incoming[key] !== undefined) local[key] = incoming[key];
    });
  }
});

function save() {
  const payload = JSON.parse(JSON.stringify(local))
  // 数字字段保持数值，避免后端收到字符串
  ;['threshold', 'pc_month', 'pc_num', 'mobile_month', 'mobile_num', 'wishlist_days'].forEach(key => {
    const parsed = Number(payload[key]);
    payload[key] = Number.isFinite(parsed) ? parsed : defaults[key];
  });
  emit('save', payload);
}

return (_ctx, _cache) => {
  const _component_VSwitch = _resolveComponent("VSwitch");
  const _component_VCol = _resolveComponent("VCol");
  const _component_VRow = _resolveComponent("VRow");
  const _component_VTextField = _resolveComponent("VTextField");
  const _component_VAlert = _resolveComponent("VAlert");
  const _component_VBtn = _resolveComponent("VBtn");

  return (_openBlock(), _createElementBlock("div", _hoisted_1, [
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
      class: "mt-1"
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
              label: "看完进度阈值(%)",
              placeholder: "默认 80",
              density: "compact",
              variant: "outlined",
              type: "number",
              "hide-details": ""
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
              "onUpdate:modelValue": _cache[4] || (_cache[4] = $event => ((local.user) = $event)),
              label: "媒体库用户名",
              placeholder: "多个关键词以 , 分隔",
              density: "compact",
              variant: "outlined",
              "hide-details": ""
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
              "onUpdate:modelValue": _cache[5] || (_cache[5] = $event => ((local.exclude) = $event)),
              label: "媒体路径排除关键词",
              placeholder: "多个关键词以 , 分隔",
              density: "compact",
              variant: "outlined",
              "hide-details": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        })
      ]),
      _: 1
    }),
    _createVNode(_component_VRow, {
      dense: "",
      class: "mt-3"
    }, {
      default: _withCtx(() => [
        _createVNode(_component_VCol, {
          cols: "12",
          md: "4"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VSwitch, {
              modelValue: local.wishlist_enabled,
              "onUpdate:modelValue": _cache[6] || (_cache[6] = $event => ((local.wishlist_enabled) = $event)),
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
              "onUpdate:modelValue": _cache[7] || (_cache[7] = $event => ((local.wishlist_onlyonce) = $event)),
              label: "保存后立即同步一次",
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
            _createVNode(_component_VTextField, {
              modelValue: local.wishlist_days,
              "onUpdate:modelValue": _cache[8] || (_cache[8] = $event => ((local.wishlist_days) = $event)),
              label: "新条目回溯天数",
              type: "number",
              min: "1",
              max: "90",
              density: "compact",
              variant: "outlined",
              "hide-details": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, { cols: "12" }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.wishlist_users,
              "onUpdate:modelValue": _cache[9] || (_cache[9] = $event => ((local.wishlist_users) = $event)),
              label: "豆瓣用户 ID",
              placeholder: "多个 ID 用英文逗号分隔",
              density: "compact",
              variant: "outlined",
              "hide-details": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "6"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.wishlist_username,
              "onUpdate:modelValue": _cache[10] || (_cache[10] = $event => ((local.wishlist_username) = $event)),
              label: "订阅归属 MoviePilot 用户",
              placeholder: "admin",
              density: "compact",
              variant: "outlined",
              "hide-details": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        }),
        _createVNode(_component_VCol, {
          cols: "12",
          md: "6"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.wishlist_cron,
              "onUpdate:modelValue": _cache[11] || (_cache[11] = $event => ((local.wishlist_cron) = $event)),
              label: "想看同步计划（5 段 cron）",
              placeholder: "0 */6 * * *",
              density: "compact",
              variant: "outlined",
              "hide-details": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        })
      ]),
      _: 1
    }),
    _createVNode(_component_VRow, {
      dense: "",
      class: "mt-1"
    }, {
      default: _withCtx(() => [
        _createVNode(_component_VCol, { cols: "12" }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.cookie,
              "onUpdate:modelValue": _cache[12] || (_cache[12] = $event => ((local.cookie) = $event)),
              label: "豆瓣 cookie",
              placeholder: "留空则每次从 cookiecloud 获取",
              density: "compact",
              variant: "outlined",
              "hide-details": ""
            }, null, 8, ["modelValue"])
          ]),
          _: 1
        })
      ]),
      _: 1
    }),
    _createVNode(_component_VRow, {
      dense: "",
      class: "mt-1"
    }, {
      default: _withCtx(() => [
        _createVNode(_component_VCol, {
          cols: "12",
          md: "3"
        }, {
          default: _withCtx(() => [
            _createVNode(_component_VTextField, {
              modelValue: local.pc_month,
              "onUpdate:modelValue": _cache[13] || (_cache[13] = $event => ((local.pc_month) = $event)),
              label: "大屏幕显示月份数",
              placeholder: "默认 3 个月，最少两个月",
              density: "compact",
              variant: "outlined",
              type: "number",
              "hide-details": ""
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
              "onUpdate:modelValue": _cache[14] || (_cache[14] = $event => ((local.pc_num) = $event)),
              label: "大屏幕每月最多显示数",
              placeholder: "50",
              density: "compact",
              variant: "outlined",
              type: "number",
              "hide-details": ""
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
              "onUpdate:modelValue": _cache[15] || (_cache[15] = $event => ((local.mobile_month) = $event)),
              label: "小屏幕显示月份数",
              placeholder: "默认 2 个月，最少两个月",
              density: "compact",
              variant: "outlined",
              type: "number",
              "hide-details": ""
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
              "onUpdate:modelValue": _cache[16] || (_cache[16] = $event => ((local.mobile_num) = $event)),
              label: "小屏幕每月最多显示数",
              placeholder: "15",
              density: "compact",
              variant: "outlined",
              type: "number",
              "hide-details": ""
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
      class: "mt-3",
      text: "想看同步读取豆瓣用户公开 RSS，无需 cookie；填写豆瓣个人主页 URL 中的用户 ID。按下方 5 段 cron 计划检查回溯天数内的新条目，默认每 6 小时一次。成功处理后按豆瓣 ID 去重；失败记录仍在 RSS 中时会继续重试，并通过 MoviePilot 消息渠道推送失败原因。RSS 只包含近期动态，无法拉取完整想看历史。订阅归属请填写实际存在的 MoviePilot 用户名。"
    }),
    _createVNode(_component_VAlert, {
      type: "info",
      variant: "tonal",
      density: "compact",
      class: "mt-2",
      text: "TMDB 映射疑似空壳时，会尝试用续集标题匹配母剧和季号；季号、年份或集数信息无法唯一确认时会跳过并记录失败原因。"
    }),
    _createVNode(_component_VAlert, {
      type: "info",
      variant: "tonal",
      density: "compact",
      class: "mt-2",
      text: "同步规则：剧集第 1 集进度达到阈值记「在看」，第 2 集起起播即记「在看」，最后一集达到阈值记「看过」；电影起播即记「在看」，达到阈值（或 Emby「已标记为已播放」/ Jellyfin 停止时达到阈值）记「看过」；已看过的条目二刷不降级。电影进度判定需 Jellyfin 的 webhook 勾选「Playback Progress」，Emby 没有进度事件，会在暂停或停止时按播放进度补记。"
    }),
    _createElementVNode("div", _hoisted_2, [
      _createVNode(_component_VBtn, {
        variant: "text",
        onClick: _cache[17] || (_cache[17] = $event => (emit('close')))
      }, {
        default: _withCtx(() => [...(_cache[18] || (_cache[18] = [
          _createTextVNode("取消", -1)
        ]))]),
        _: 1
      }),
      _createVNode(_component_VBtn, {
        color: "primary",
        onClick: save
      }, {
        default: _withCtx(() => [...(_cache[19] || (_cache[19] = [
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
