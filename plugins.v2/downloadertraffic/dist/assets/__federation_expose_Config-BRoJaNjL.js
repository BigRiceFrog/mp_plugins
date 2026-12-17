import { importShared } from './__federation_fn_import-JrT3xvdd.js';
import { u as useNarrow } from './useNarrow-DoB6roQs.js';
import { _ as _export_sfc } from './_plugin-vue_export-helper-pcqpp-6-.js';

const {unref:_unref,resolveComponent:_resolveComponent,createVNode:_createVNode,createElementVNode:_createElementVNode,toDisplayString:_toDisplayString,createTextVNode:_createTextVNode,withCtx:_withCtx,openBlock:_openBlock,createElementBlock:_createElementBlock,createCommentVNode:_createCommentVNode,withKeys:_withKeys,normalizeClass:_normalizeClass} = await importShared('vue');


const _hoisted_1 = { class: "dt-header" };
const _hoisted_2 = { class: "dt-header-row" };
const _hoisted_3 = { class: "dt-title-wrap" };
const _hoisted_4 = { class: "dt-title-icon" };
const _hoisted_5 = { class: "dt-header-actions" };
const _hoisted_6 = { class: "dt-body" };
const _hoisted_7 = { key: 0 };
const _hoisted_8 = { class: "dt-actions" };
const _hoisted_9 = { class: "dt-panel-body" };
const _hoisted_10 = { class: "dt-switch-row" };
const _hoisted_11 = { class: "dt-grid" };
const _hoisted_12 = { class: "dt-panel-body" };
const _hoisted_13 = { class: "dt-grid" };
const _hoisted_14 = { class: "dt-panel-body dt-stack" };
const _hoisted_15 = { class: "dt-danger-zone" };

const {ref,computed,onMounted} = await importShared('vue');


const _sfc_main = {
  __name: 'Config',
  props: {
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
},
  emits: ['save', 'close'],
  setup(__props, { emit: __emit }) {

const props = __props;
const emit = __emit;

// 窄屏（手机 / 桌面窄弹窗）判定
const { target: rootEl, narrow } = useNarrow(640);

// 后端 API 路由以插件类名 DownloaderTraffic 为前缀注册
const pid = computed(() => {
  const v = props.pluginId;
  return v && v !== 'downloadertraffic' ? v : 'DownloaderTraffic'
});
const base = computed(() => `plugin/${pid.value}`);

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
});

const downloaderItems = ref([]);
const loadingItems = ref(false);
const collectBusy = ref(false);
const limitBusy = ref(false);
const resetBusy = ref(false);
const actionMsg = ref('');
// 清空历史数据：二次确认对话框
const clearDialog = ref(false);
const clearInput = ref('');
const clearBusy = ref(false);
const clearOk = computed(() => clearInput.value.trim() === '清空');

function showAction(msg, isError = false) {
  actionMsg.value = isError ? msg : `✅ ${msg}`;
}

async function doCollect() {
  collectBusy.value = true;
  actionMsg.value = '';
  try {
    const r = await props.api.get(`${base.value}/collect`);
    const payload = r?.data ?? r;
    showAction(payload?.ok ? '已触发采集，可稍后打开详情页查看' : `采集失败：${payload?.error || ''}`, !payload?.ok);
  } catch (e) {
    showAction(`采集请求失败：${e?.message || e}`, true);
  } finally {
    collectBusy.value = false;
  }
}

async function doTestLimit() {
  limitBusy.value = true;
  actionMsg.value = '';
  try {
    const r = await props.api.post(`${base.value}/test-limit`);
    const payload = r?.data ?? r;
    showAction(
      payload?.ok
        ? `已按超限限速 上传${payload.upload_kb ?? 0}/下载${payload.download_kb ?? 0} KB/s 设置 ${payload.applied_count ?? 0} 个下载器`
        : `操作失败：${payload?.error || ''}`,
      !payload?.ok
    );
  } catch (e) {
    showAction(`请求失败：${e?.message || e}`, true);
  } finally {
    limitBusy.value = false;
  }
}

async function doReset() {
  resetBusy.value = true;
  actionMsg.value = '';
  try {
    const r = await props.api.post(`${base.value}/reset-limit`);
    const payload = r?.data ?? r;
    showAction(
      payload?.ok
        ? `已按恢复限速 上传${payload.upload_kb ?? 0}/下载${payload.download_kb ?? 0} KB/s 设置 ${payload.reset_count ?? 0} 个下载器`
        : `操作失败：${payload?.error || ''}`,
      !payload?.ok
    );
  } catch (e) {
    showAction(`请求失败：${e?.message || e}`, true);
  } finally {
    resetBusy.value = false;
  }
}

function openClearDialog() {
  clearInput.value = '';
  clearDialog.value = true;
}
function closeClearDialog() {
  clearDialog.value = false;
  clearInput.value = '';
}
async function doClear() {
  clearBusy.value = true;
  actionMsg.value = '';
  try {
    const r = await props.api.post(`${base.value}/clear`);
    const payload = r?.data ?? r;
    if (payload?.ok) {
      showAction(`已清空历史数据（records ${payload.deleted_records ?? 0} / snapshots ${payload.deleted_snapshots ?? 0}），下次采集重新入账`);
      clearDialog.value = false;
    } else {
      showAction(`清空失败：${payload?.error || ''}`, true);
    }
  } catch (e) {
    showAction(`请求失败：${e?.message || e}`, true);
  } finally {
    clearBusy.value = false;
    clearInput.value = '';
  }
}

onMounted(async () => {
  const c = props.initialConfig || {};
  const dl = c.downloaders;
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
  };

  if (props.api && props.api.get) {
    loadingItems.value = true;
    try {
      const res = await props.api.get(`${base.value}/downloaders`);
      const body = unwrap(res) || {};
      const payload = Array.isArray(body) ? body : (body.data ?? body);
      downloaderItems.value = Array.isArray(payload) ? payload : [];
    } catch (e) {
      console.error('读取下载器列表失败', e);
    } finally {
      loadingItems.value = false;
    }
  }
});

function save() {
  emit('save', { ...local.value });
}

return (_ctx, _cache) => {
  const _component_VIcon = _resolveComponent("VIcon");
  const _component_VBtn = _resolveComponent("VBtn");
  const _component_VDivider = _resolveComponent("VDivider");
  const _component_VAlert = _resolveComponent("VAlert");
  const _component_VSwitch = _resolveComponent("VSwitch");
  const _component_VTextField = _resolveComponent("VTextField");
  const _component_VSelect = _resolveComponent("VSelect");
  const _component_VCard = _resolveComponent("VCard");
  const _component_VTextarea = _resolveComponent("VTextarea");
  const _component_VCardTitle = _resolveComponent("VCardTitle");
  const _component_VCardText = _resolveComponent("VCardText");
  const _component_VSpacer = _resolveComponent("VSpacer");
  const _component_VCardActions = _resolveComponent("VCardActions");
  const _component_VDialog = _resolveComponent("VDialog");

  return (_openBlock(), _createElementBlock("div", {
    ref_key: "rootEl",
    ref: rootEl,
    class: _normalizeClass(["dt-config", { 'dt-narrow': _unref(narrow) }])
  }, [
    _createElementVNode("div", _hoisted_1, [
      _createElementVNode("div", _hoisted_2, [
        _createElementVNode("div", _hoisted_3, [
          _createElementVNode("div", _hoisted_4, [
            _createVNode(_component_VIcon, {
              icon: "mdi-cog-outline",
              size: "18"
            })
          ]),
          _cache[15] || (_cache[15] = _createElementVNode("div", { class: "dt-title" }, "下载器流量统计 · 配置", -1))
        ]),
        _createElementVNode("div", _hoisted_5, [
          _createVNode(_component_VBtn, {
            icon: "mdi-content-save",
            variant: "text",
            color: "primary",
            "aria-label": "保存",
            onClick: save
          }),
          _createVNode(_component_VBtn, {
            icon: "mdi-close",
            variant: "text",
            "aria-label": "关闭",
            onClick: _cache[0] || (_cache[0] = $event => (emit('close')))
          })
        ])
      ])
    ]),
    _createVNode(_component_VDivider),
    _createElementVNode("div", _hoisted_6, [
      (actionMsg.value)
        ? (_openBlock(), _createElementBlock("div", _hoisted_7, [
            _createVNode(_component_VAlert, {
              density: "compact",
              variant: "tonal",
              type: actionMsg.value.includes('失败') ? 'error' : 'success'
            }, {
              default: _withCtx(() => [
                _createTextVNode(_toDisplayString(actionMsg.value), 1)
              ]),
              _: 1
            }, 8, ["type"])
          ]))
        : _createCommentVNode("", true),
      _createElementVNode("div", _hoisted_8, [
        _createVNode(_component_VBtn, {
          color: "primary",
          variant: "tonal",
          class: "dt-action-btn",
          loading: collectBusy.value,
          onClick: doCollect
        }, {
          default: _withCtx(() => [...(_cache[16] || (_cache[16] = [
            _createTextVNode("立即采集流量", -1)
          ]))]),
          _: 1
        }, 8, ["loading"]),
        _createVNode(_component_VBtn, {
          color: "warning",
          variant: "tonal",
          class: "dt-action-btn",
          loading: limitBusy.value,
          onClick: doTestLimit
        }, {
          default: _withCtx(() => [...(_cache[17] || (_cache[17] = [
            _createTextVNode("测试限速", -1)
          ]))]),
          _: 1
        }, 8, ["loading"]),
        _createVNode(_component_VBtn, {
          color: "success",
          variant: "tonal",
          class: "dt-action-btn",
          loading: resetBusy.value,
          onClick: doReset
        }, {
          default: _withCtx(() => [...(_cache[18] || (_cache[18] = [
            _createTextVNode("测试月初恢复", -1)
          ]))]),
          _: 1
        }, 8, ["loading"])
      ]),
      _createVNode(_component_VCard, {
        variant: "outlined",
        class: "dt-panel"
      }, {
        default: _withCtx(() => [
          _cache[20] || (_cache[20] = _createElementVNode("div", { class: "dt-panel-head" }, [
            _createElementVNode("span", { class: "dt-panel-title" }, "基础与采集")
          ], -1)),
          _createElementVNode("div", _hoisted_9, [
            _createElementVNode("div", _hoisted_10, [
              _cache[19] || (_cache[19] = _createElementVNode("div", null, [
                _createElementVNode("div", { class: "dt-switch-title" }, "启用插件"),
                _createElementVNode("div", { class: "dt-switch-sub" }, "开启后按 Cron 周期自动采集下载器流量")
              ], -1)),
              _createVNode(_component_VSwitch, {
                modelValue: local.value.enabled,
                "onUpdate:modelValue": _cache[1] || (_cache[1] = $event => ((local.value.enabled) = $event)),
                color: "primary",
                "hide-details": "",
                density: "compact"
              }, null, 8, ["modelValue"])
            ]),
            _createElementVNode("div", _hoisted_11, [
              _createVNode(_component_VTextField, {
                modelValue: local.value.cron,
                "onUpdate:modelValue": _cache[2] || (_cache[2] = $event => ((local.value.cron) = $event)),
                label: "采集周期 (Cron 表达式)",
                placeholder: "*/30 * * * *",
                variant: "outlined",
                density: "compact",
                hint: "默认每 30 分钟采集一次",
                "persistent-hint": ""
              }, null, 8, ["modelValue"]),
              _createVNode(_component_VSelect, {
                modelValue: local.value.downloaders,
                "onUpdate:modelValue": _cache[3] || (_cache[3] = $event => ((local.value.downloaders) = $event)),
                items: downloaderItems.value,
                loading: loadingItems.value,
                label: "指定下载器（留空=全部）",
                multiple: "",
                chips: "",
                clearable: "",
                variant: "outlined",
                density: "compact",
                hint: "从 MP 已配置下载器中选择；留空则统计全部",
                "persistent-hint": ""
              }, null, 8, ["modelValue", "items", "loading"])
            ])
          ])
        ]),
        _: 1
      }),
      _createVNode(_component_VCard, {
        variant: "outlined",
        class: "dt-panel"
      }, {
        default: _withCtx(() => [
          _cache[21] || (_cache[21] = _createElementVNode("div", { class: "dt-panel-head" }, [
            _createElementVNode("span", { class: "dt-panel-title" }, "月度限速与恢复策略")
          ], -1)),
          _createElementVNode("div", _hoisted_12, [
            _createElementVNode("div", _hoisted_13, [
              _createVNode(_component_VTextField, {
                modelValue: local.value.upload_threshold_gb,
                "onUpdate:modelValue": _cache[4] || (_cache[4] = $event => ((local.value.upload_threshold_gb) = $event)),
                modelModifiers: { number: true },
                label: "月度上传阈值 (GB)",
                type: "number",
                placeholder: "0",
                variant: "outlined",
                density: "compact",
                hint: "自然月累计上传达标后触发全局限速；0=不启用",
                "persistent-hint": ""
              }, null, 8, ["modelValue"]),
              _createVNode(_component_VTextField, {
                modelValue: local.value.recovery_cron,
                "onUpdate:modelValue": _cache[5] || (_cache[5] = $event => ((local.value.recovery_cron) = $event)),
                label: "月初恢复触发时间 (Cron)",
                placeholder: "30 0 1 * *",
                variant: "outlined",
                density: "compact",
                hint: "默认每月 1 号 00:30（30 0 1 * *）",
                "persistent-hint": ""
              }, null, 8, ["modelValue"]),
              _createVNode(_component_VTextField, {
                modelValue: local.value.limit_speed_kb,
                "onUpdate:modelValue": _cache[6] || (_cache[6] = $event => ((local.value.limit_speed_kb) = $event)),
                modelModifiers: { number: true },
                label: "超限上传限速 (KB/s)",
                type: "number",
                placeholder: "0",
                variant: "outlined",
                density: "compact",
                hint: "0=达到阈值也不限上传",
                "persistent-hint": ""
              }, null, 8, ["modelValue"]),
              _createVNode(_component_VTextField, {
                modelValue: local.value.limit_download_kb,
                "onUpdate:modelValue": _cache[7] || (_cache[7] = $event => ((local.value.limit_download_kb) = $event)),
                modelModifiers: { number: true },
                label: "超限下载限速 (KB/s)",
                type: "number",
                placeholder: "0",
                variant: "outlined",
                density: "compact",
                hint: "0=达到阈值也不限下载",
                "persistent-hint": ""
              }, null, 8, ["modelValue"]),
              _createVNode(_component_VTextField, {
                modelValue: local.value.recovery_speed_kb,
                "onUpdate:modelValue": _cache[8] || (_cache[8] = $event => ((local.value.recovery_speed_kb) = $event)),
                modelModifiers: { number: true },
                label: "月初恢复上传限速 (KB/s)",
                type: "number",
                placeholder: "0",
                variant: "outlined",
                density: "compact",
                hint: "如 4096=4M/s；0=完全放开",
                "persistent-hint": ""
              }, null, 8, ["modelValue"]),
              _createVNode(_component_VTextField, {
                modelValue: local.value.recovery_download_kb,
                "onUpdate:modelValue": _cache[9] || (_cache[9] = $event => ((local.value.recovery_download_kb) = $event)),
                modelModifiers: { number: true },
                label: "月初恢复下载限速 (KB/s)",
                type: "number",
                placeholder: "0",
                variant: "outlined",
                density: "compact",
                hint: "0=完全放开",
                "persistent-hint": ""
              }, null, 8, ["modelValue"])
            ])
          ])
        ]),
        _: 1
      }),
      _createVNode(_component_VCard, {
        variant: "outlined",
        class: "dt-panel"
      }, {
        default: _withCtx(() => [
          _cache[22] || (_cache[22] = _createElementVNode("div", { class: "dt-panel-head" }, [
            _createElementVNode("span", { class: "dt-panel-title" }, "数据保留与站点映射")
          ], -1)),
          _createElementVNode("div", _hoisted_14, [
            _createVNode(_component_VTextField, {
              modelValue: local.value.retention_days,
              "onUpdate:modelValue": _cache[10] || (_cache[10] = $event => ((local.value.retention_days) = $event)),
              modelModifiers: { number: true },
              label: "历史数据保留天数 (天)",
              type: "number",
              placeholder: "0",
              variant: "outlined",
              density: "compact",
              hint: "0=保留全部历史（默认，历史总计饼图才有意义）；填 >0 则自动清理超期记录",
              "persistent-hint": ""
            }, null, 8, ["modelValue"]),
            _createVNode(_component_VTextarea, {
              modelValue: local.value.site_domain_map,
              "onUpdate:modelValue": _cache[11] || (_cache[11] = $event => ((local.value.site_domain_map) = $event)),
              label: "手动站点域名映射",
              rows: "3",
              variant: "outlined",
              density: "compact",
              placeholder: "AGSVPT=tracker.agsvpt.cn",
              hint: "每行一条「站点名=域名」，多个域名用逗号分隔；用于 tracker 域名与站点域名不一致的情况",
              "persistent-hint": ""
            }, null, 8, ["modelValue"])
          ])
        ]),
        _: 1
      }),
      _createElementVNode("div", _hoisted_15, [
        _cache[24] || (_cache[24] = _createElementVNode("div", { class: "dt-danger-text" }, [
          _createElementVNode("div", { class: "dt-danger-title" }, "危险操作：清空历史数据"),
          _createElementVNode("div", { class: "dt-danger-sub" }, "永久删除所有已采集流量记录与基准快照，不可恢复")
        ], -1)),
        _createVNode(_component_VBtn, {
          color: "error",
          variant: "tonal",
          density: "comfortable",
          onClick: openClearDialog
        }, {
          default: _withCtx(() => [...(_cache[23] || (_cache[23] = [
            _createTextVNode("清空历史数据", -1)
          ]))]),
          _: 1
        })
      ])
    ]),
    _createVNode(_component_VDialog, {
      modelValue: clearDialog.value,
      "onUpdate:modelValue": _cache[14] || (_cache[14] = $event => ((clearDialog).value = $event)),
      "max-width": _unref(narrow) ? 'calc(100vw - 32px)' : 440,
      persistent: ""
    }, {
      default: _withCtx(() => [
        _createVNode(_component_VCard, null, {
          default: _withCtx(() => [
            _createVNode(_component_VCardTitle, { class: "text-error" }, {
              default: _withCtx(() => [...(_cache[25] || (_cache[25] = [
                _createTextVNode("清空全部历史数据？", -1)
              ]))]),
              _: 1
            }),
            _createVNode(_component_VCardText, null, {
              default: _withCtx(() => [
                _cache[26] || (_cache[26] = _createElementVNode("p", null, [
                  _createTextVNode("此操作将"),
                  _createElementVNode("strong", null, "永久删除"),
                  _createTextVNode("插件已采集的所有历史流量记录（含种子基准快照），"),
                  _createElementVNode("strong", null, "不可恢复"),
                  _createTextVNode("。")
                ], -1)),
                _cache[27] || (_cache[27] = _createElementVNode("p", null, [
                  _createTextVNode("清空后，下一次采集会以各种子当前累计值为基准"),
                  _createElementVNode("strong", null, "重新入账"),
                  _createTextVNode("。")
                ], -1)),
                _createVNode(_component_VTextField, {
                  modelValue: clearInput.value,
                  "onUpdate:modelValue": _cache[12] || (_cache[12] = $event => ((clearInput).value = $event)),
                  label: "请输入「清空」以确认",
                  variant: "outlined",
                  density: "compact",
                  class: "mt-2",
                  disabled: clearBusy.value,
                  onKeyup: _cache[13] || (_cache[13] = _withKeys($event => (clearOk.value && !clearBusy.value && doClear()), ["enter"]))
                }, null, 8, ["modelValue", "disabled"])
              ]),
              _: 1
            }),
            _createVNode(_component_VCardActions, null, {
              default: _withCtx(() => [
                _createVNode(_component_VSpacer),
                _createVNode(_component_VBtn, {
                  variant: "text",
                  disabled: clearBusy.value,
                  onClick: closeClearDialog
                }, {
                  default: _withCtx(() => [...(_cache[28] || (_cache[28] = [
                    _createTextVNode("取消", -1)
                  ]))]),
                  _: 1
                }, 8, ["disabled"]),
                _createVNode(_component_VBtn, {
                  color: "error",
                  variant: "tonal",
                  disabled: !clearOk.value,
                  loading: clearBusy.value,
                  onClick: doClear
                }, {
                  default: _withCtx(() => [...(_cache[29] || (_cache[29] = [
                    _createTextVNode("确认清空", -1)
                  ]))]),
                  _: 1
                }, 8, ["disabled", "loading"])
              ]),
              _: 1
            })
          ]),
          _: 1
        })
      ]),
      _: 1
    }, 8, ["modelValue", "max-width"])
  ], 2))
}
}

};
const Config = /*#__PURE__*/_export_sfc(_sfc_main, [['__scopeId',"data-v-0c1e097e"]]);

export { Config as default };
