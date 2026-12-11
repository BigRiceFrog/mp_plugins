"""
订阅规则拦截提醒

订阅自动搜索已经找到匹配资源，但资源被 MoviePilot 的过滤规则或订阅筛选条件拦截、
没有自动下载时，通过企业微信发送提醒。同一条资源在去重周期内只提醒一次，避免
定时搜索反复打扰。

实现说明：MoviePilot 的订阅搜索本身已在「订阅活动」中记录每条被拒绝的资源及其原因
（优先级过滤规则 / 订阅筛选条件 / 洗版升级范围）。这里只包装订阅活动的收尾方法，
在一轮订阅搜索结束时读取这份结果并汇总提醒，不重复执行过滤，也不改动搜索链路。
"""

import base64
import hashlib
import json
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fastapi import Body
from app.schemas.types import MessageType, NotificationChannel
from app.sdk.logging import logger
from app.plugins import _PluginBase

try:
    from app.application.subscription.activity import (
        SubscriptionActivityRun,
        SubscriptionActivityService,
    )
except Exception as activity_import_error:  # 版本不匹配时保持插件可加载
    SubscriptionActivityRun = None
    SubscriptionActivityService = None
    _ACTIVITY_IMPORT_ERROR = activity_import_error
else:
    _ACTIVITY_IMPORT_ERROR = None

# 运行时钩子状态挂在订阅活动类上，插件重载后仍能复用同一份实例引用
_STATE_ATTR = "_subscribe_rule_notifier_state"
_INSTALL_LOCK = threading.RLock()

# 订阅活动记录中的拒绝原因
REASON_RULE = "不符合优先级过滤规则"
REASON_SCOPE = "不符合洗版范围或升级优先级"
REASON_FILTER_FALLBACK = "不符合筛选条件"

# 去重记录最多保留的条目数
_MAX_NOTIFIED = 2000
# 详情页通知记录最多保留的条目数
_MAX_HISTORY = 300
# 一次「推送选中」最多重发的条数
_MAX_REPUSH = 10
# 重推时请求最多等待的秒数，超时后转后台继续
_REPUSH_WAIT = 12
# 通知记录并发写入锁
_HISTORY_LOCK = threading.RLock()
# 通知渠道展示名
_CHANNEL_LABELS = {
    "qq": "QQ",
    "wechat": "企业微信",
    "wecom_bot": "企微群机器人",
    "web": "MP 通知中心",
    "all": "所有已启用渠道",
}
# 拦截原因的短标签：手机端窄屏下，逐条附带完整原因会把条目挤成多行
_REASON_SHORT = {
    REASON_RULE: "优先级",
    REASON_SCOPE: "洗版",
    REASON_FILTER_FALLBACK: "筛选",
}

# 请求企微群机器人与下载封面图时使用的 UA
_UA = "Mozilla/5.0 (compatible; MoviePilot-SubscribeRuleNotifier/1.0)"

# 详情页多选删除用的样式：颜色统一取 Vuetify 主题变量，自动跟随深浅色模式
_PAGE_CSS = (
    ".srn-bar{display:flex;align-items:center;flex-wrap:wrap;gap:8px;padding:10px 12px;"
    "margin:0 0 12px;border-radius:12px;background:rgba(var(--v-theme-on-surface),0.04);"
    "border:1px solid rgba(var(--v-theme-on-surface),0.09)}"
    ".srn-all{display:inline-flex;align-items:center;gap:6px;cursor:pointer;font-size:13px;"
    "color:rgba(var(--v-theme-on-surface),0.75);user-select:none}"
    ".srn-bar .srn-cb{width:18px;height:18px;margin:0;cursor:pointer;accent-color:rgb(var(--v-theme-primary))}"
    ".srn-count{font-size:12px;color:rgba(var(--v-theme-on-surface),0.6);min-width:46px}"
    ".srn-gap{flex:1 1 auto}"
    ".srn-btn{height:32px;padding:0 14px;border:0;border-radius:8px;font-size:13px;font-weight:600;"
    "cursor:pointer;display:inline-flex;align-items:center;justify-content:center;line-height:1;"
    "font-family:inherit;transition:opacity .15s ease}"
    ".srn-btn:disabled{cursor:not-allowed}"
    ".srn-danger{background:rgba(var(--v-theme-error),0.16);color:rgb(var(--v-theme-error))}"
    ".srn-ghost{background:transparent;color:rgba(var(--v-theme-on-surface),0.65);"
    "border:1px solid rgba(var(--v-theme-on-surface),0.18)}"
    ".srn-tip{font-size:12px;color:rgba(var(--v-theme-on-surface),0.55);margin:-4px 2px 12px;line-height:1.5}"
    ".srn-check{display:inline-flex;align-items:center;justify-content:center;padding-top:2px}"
    ".srn-check input{width:20px;height:20px;margin:0;cursor:pointer;accent-color:rgb(var(--v-theme-primary))}"
    ".srn-row{transition:background-color .15s ease,border-color .15s ease}"
    ".srn-row.srn-on{background:rgba(var(--v-theme-primary),0.06)!important;"
    "border-color:rgba(var(--v-theme-primary),0.55)!important}"
    ".srn-primary{background:rgba(var(--v-theme-primary),0.16);color:rgb(var(--v-theme-primary))}"
    ".srn-tip-bad{color:rgb(var(--v-theme-error))!important}"
    ".srn-empty{text-align:center;padding:28px 0;font-size:14px;color:rgba(var(--v-theme-on-surface),0.55)}"
)

# 详情页多选删除的前端逻辑：插件页只能下发组件树，交互通过内联事件调用这里的全局对象
_PAGE_JS = (
    "(function () {"
    "var sel = {};"
    "function q(id) { return document.getElementById(id); }"
    "function ids() { var out = [], k; for (k in sel) { if (sel[k]) { out.push(k); } } return out; }"
    "function boxes() { return document.querySelectorAll('input.srn-cb[data-id]'); }"
    "function rows() { return document.querySelectorAll('.srn-row[data-id]'); }"
    "function label(btn, text) {"
    "var t = btn ? btn.querySelector('.srn-txt') : null;"
    "if (t) { t.textContent = text; }"
    "}"
    "function hint(text, bad) {"
    "var tip = q('srn-tip');"
    "if (!tip) { return; }"
    "tip.textContent = text;"
    "tip.className = bad ? 'srn-tip srn-tip-bad' : 'srn-tip';"
    "}"
    "function markRow(el, on) {"
    "var row = el && el.closest ? el.closest('.srn-row') : null;"
    "if (row) { row.classList.toggle('srn-on', !!on); }"
    "}"
    "function pad(n) { return (n < 10 ? '0' : '') + n; }"
    "function fmt(ts) {"
    "var d = new Date(ts * 1000);"
    "return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())"
    "+ ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());"
    "}"
    "function restat() {"
    "var list = rows(), total = list.length, ok = 0, latest = 0, i, ts, e;"
    "for (i = 0; i < total; i++) {"
    "if (list[i].getAttribute('data-status') === 'success') { ok++; }"
    "ts = parseFloat(list[i].getAttribute('data-time')) || 0;"
    "if (ts > latest) { latest = ts; }"
    "}"
    "e = q('srn-stat-total'); if (e) { e.textContent = String(total); }"
    "e = q('srn-stat-success'); if (e) { e.textContent = String(ok); }"
    "e = q('srn-stat-latest'); if (e) { e.textContent = total ? fmt(latest) : '暂无记录'; }"
    "e = q('srn-empty'); if (e) { e.style.display = total ? 'none' : 'block'; }"
    "var bar = document.querySelector('.srn-bar');"
    "if (bar) { bar.style.display = total ? '' : 'none'; }"
    "var tip = q('srn-tip');"
    "if (tip) { tip.style.display = total ? '' : 'none'; }"
    "}"
    "function sync() {"
    "var n = ids().length;"
    "var cnt = q('srn-count');"
    "if (cnt) { cnt.textContent = n ? '已选 ' + n + ' 条' : '未选择'; }"
    "var btn = q('srn-delete');"
    "if (btn) {"
    "btn.disabled = n === 0;"
    "btn.style.opacity = n ? '1' : '0.45';"
    "if (btn.getAttribute('data-armed') !== '1') {"
    "label(btn, n ? '删除选中 (' + n + ')' : '删除选中');"
    "}"
    "}"
    "var push = q('srn-push');"
    "if (push && push.getAttribute('data-busy') !== '1') {"
    "push.disabled = n === 0;"
    "push.style.opacity = n ? '1' : '0.45';"
    "}"
    "var all = q('srn-all');"
    "if (all) {"
    "var list = boxes(), total = list.length, picked = 0, i;"
    "for (i = 0; i < total; i++) { if (list[i].checked) { picked++; } }"
    "all.checked = total > 0 && picked === total;"
    "all.disabled = total === 0;"
    "}"
    "}"
    "function toggle(el, id) {"
    "if (el.checked) { sel[id] = 1; } else { delete sel[id]; }"
    "markRow(el, el.checked); sync();"
    "}"
    "function all(el) {"
    "sel = {};"
    "var list = boxes(), i, box;"
    "for (i = 0; i < list.length; i++) {"
    "box = list[i];"
    "box.checked = el.checked;"
    "if (el.checked) { sel[box.getAttribute('data-id')] = 1; }"
    "markRow(box, el.checked);"
    "}"
    "sync();"
    "}"
    "function post(path, body, done) {"
    "var api = window.MoviePilotAPI;"
    "if (!api || typeof api.post !== 'function') {"
    "done(false, { message: '接口未就绪，请刷新页面后重试' });"
    "return;"
    "}"
    "api.post('plugin/SubscribeRuleNotifier/' + path, body).then(function (r) {"
    "if (r && r.success === false) { done(false, r); return; }"
    "done(true, r || {});"
    "}).catch(function (e) {"
    "console.error(e);"
    "done(false, { message: '请求失败，请稍后重试' });"
    "});"
    "}"
    "function drop(list) {"
    "var cards = rows(), i, k, card;"
    "for (i = 0; i < cards.length; i++) {"
    "card = cards[i];"
    "for (k = 0; k < list.length; k++) {"
    "if (card.getAttribute('data-id') === list[k]) {"
    "if (card.parentNode) { card.parentNode.removeChild(card); }"
    "break;"
    "}"
    "}"
    "}"
    "sel = {};"
    "sync();"
    "restat();"
    "}"
    "function del(btn) {"
    "var list = ids();"
    "if (!list.length) { return; }"
    "if (btn.getAttribute('data-armed') !== '1') {"
    "btn.setAttribute('data-armed', '1');"
    "label(btn, '确认删除 ' + list.length + ' 条？');"
    "if (window.__srnDelTimer) { clearTimeout(window.__srnDelTimer); }"
    "window.__srnDelTimer = setTimeout(function () {"
    "btn.setAttribute('data-armed', '0'); sync();"
    "}, 5000);"
    "return;"
    "}"
    "if (window.__srnDelTimer) { clearTimeout(window.__srnDelTimer); window.__srnDelTimer = null; }"
    "btn.setAttribute('data-armed', '0');"
    "btn.disabled = true;"
    "btn.style.opacity = '0.6';"
    "label(btn, '删除中…');"
    "post('clear', { ids: list }, function (ok, r) {"
    "btn.disabled = false;"
    "btn.style.opacity = '1';"
    "label(btn, '删除选中');"
    "if (!ok) {"
    "sync();"
    "hint('删除失败：' + ((r && r.message) || '未知错误'), true);"
    "return;"
    "}"
    "drop(list);"
    "hint('已删除 ' + (r.removed || list.length) + ' 条记录'"
    "+ (r.dedupe_cleared ? '，同步清除 ' + r.dedupe_cleared + ' 条去重缓存' : '')"
    "+ '，这些资源之后可以再次提醒');"
    "});"
    "}"
    "function clearAll(btn) {"
    "if (btn.getAttribute('data-armed') !== '1') {"
    "btn.setAttribute('data-armed', '1');"
    "btn.textContent = '确认全部清除？';"
    "if (window.__srnClearTimer) { clearTimeout(window.__srnClearTimer); }"
    "window.__srnClearTimer = setTimeout(function () {"
    "btn.setAttribute('data-armed', '0'); btn.textContent = '全部清除';"
    "}, 4000);"
    "return;"
    "}"
    "if (window.__srnClearTimer) { clearTimeout(window.__srnClearTimer); window.__srnClearTimer = null; }"
    "btn.setAttribute('data-armed', '0');"
    "btn.disabled = true;"
    "btn.textContent = '清除中…';"
    "post('clear', { ids: [] }, function (ok, r) {"
    "btn.disabled = false;"
    "btn.textContent = '全部清除';"
    "if (!ok) {"
    "hint('清除失败：' + ((r && r.message) || '未知错误'), true);"
    "return;"
    "}"
    "var cards = rows(), i;"
    "for (i = 0; i < cards.length; i++) {"
    "if (cards[i].parentNode) { cards[i].parentNode.removeChild(cards[i]); }"
    "}"
    "sel = {};"
    "sync();"
    "restat();"
    "hint('已清空全部通知记录与去重缓存');"
    "});"
    "}"
    "function push(btn) {"
    "var list = ids();"
    "if (!list.length) { return; }"
    "btn.setAttribute('data-busy', '1');"
    "btn.disabled = true;"
    "btn.style.opacity = '0.6';"
    "label(btn, '推送中…');"
    "post('push', { ids: list }, function (ok, r) {"
    "btn.setAttribute('data-busy', '0');"
    "btn.style.opacity = '1';"
    "label(btn, '推送选中');"
    "sync();"
    "if (!ok) {"
    "hint('推送失败：' + ((r && r.message) || '未知错误'), true);"
    "return;"
    "}"
    "hint((r && r.message) || ('已推送 ' + list.length + ' 条'));"
    "});"
    "}"
    "sync();"
    "return { toggle: toggle, all: all, del: del, clearAll: clearAll, push: push, sync: sync };"
    "})()"
)


def _escape_attr(script: str) -> str:
    """把脚本转义成可放进 HTML 属性的形式，浏览器解析属性时会再还原。"""
    return script.replace("&", "&amp;").replace('"', "&quot;")


def _subscribe_key(subscribe: Any) -> str:
    """订阅在去重缓存中的键，与订阅活动保持一致。"""
    key = getattr(subscribe, "activity_key", None)
    return str(key) if key else f"id:{getattr(subscribe, 'id', '')}"


def _active_instance(activity_class: Any) -> Optional[Any]:
    """返回已启用且仍在运行的插件实例。"""
    state = getattr(activity_class, _STATE_ATTR, None)
    if not state:
        return None
    instance = state.get("instance")
    if instance is not None and getattr(instance, "_enabled", False):
        return instance
    return None


def _wrap_finish(original):
    """包装订阅活动收尾，在同一轮搜索结束时汇总发送一次提醒。"""

    def wrapper(run):
        result = original(run)
        try:
            instance = _active_instance(type(run))
            if instance is not None:
                instance.flush_rejections(run)
        except Exception as error:
            logger.error(f"【订阅规则拦截提醒】汇总提醒失败：{error}")
        return result

    wrapper.__srn_wrapped__ = True
    wrapper.__wrapped__ = original
    return wrapper


def _install_runtime_patch() -> bool:
    """幂等地安装订阅活动运行时钩子。"""
    if SubscriptionActivityRun is None or SubscriptionActivityService is None:
        logger.error(f"【订阅规则拦截提醒】当前 MoviePilot 缺少订阅活动接口，插件无法工作：{_ACTIVITY_IMPORT_ERROR}")
        return False
    with _INSTALL_LOCK:
        if not hasattr(SubscriptionActivityRun, _STATE_ATTR):
            setattr(SubscriptionActivityRun, _STATE_ATTR, {"instance": None})
        current_finish = getattr(SubscriptionActivityService, "_finish_run", None)
        if current_finish is None:
            logger.error("【订阅规则拦截提醒】当前 MoviePilot 订阅活动接口已变化，插件无法工作")
            return False
        if not getattr(current_finish, "__srn_wrapped__", False):
            SubscriptionActivityService._finish_run = staticmethod(_wrap_finish(current_finish))
            logger.info("【订阅规则拦截提醒】运行时钩子已就绪")
        return True


class SubscribeRuleNotifier(_PluginBase):
    # 插件名称
    plugin_name = "订阅规则拦截提醒"
    # 插件描述
    plugin_desc = "订阅搜索找到匹配资源、但被过滤规则拦截未下载时，通过 QQ、企业微信（应用/群机器人 Webhook）或 MP 通知中心提醒；插件详情页可查看推送记录，同一资源不会反复打扰。"
    # 插件图标
    plugin_icon = "QQ_A.png"
    # 插件版本
    plugin_version = "1.0.7"
    # 插件作者
    plugin_author = "BigRiceFrog"
    # 作者主页
    author_url = "https://github.com/BigRiceFrog/mp_plugins"
    # 插件配置项ID前缀
    plugin_config_prefix = "SubscribeRuleNotifier_"
    # 加载顺序
    plugin_order = 100
    # 可使用的用户级别
    auth_level = 2
    # 日志前缀
    LOG_TAG = "【订阅规则拦截提醒】"

    # 私有属性
    _enabled = False
    # 通知渠道：qq=QQ，wechat=企业微信应用，wecom_bot=企微群机器人，web=MP 通知中心，all=所有已启用渠道
    _channels: List[str] = ["qq"]
    # 企业微信群机器人 Webhook 地址
    _wecom_webhook = ""
    # 仅在本轮没有任何资源通过规则时提醒
    _only_when_none_passed = True
    # 需要提醒的拦截原因：rule=优先级过滤规则，filter=订阅筛选条件，best_version=洗版/升级范围
    _notify_scope: List[str] = ["rule", "filter"]
    # 同一资源的去重天数
    _dedupe_days = 30
    # 单条通知最多列出的资源数
    _max_items = 10
    # 详情页通知记录保存天数
    _history_days = 30

    def init_plugin(self, config: dict = None):
        if config:
            self._enabled = bool(config.get("enabled", False))
            channels = config.get("channels")
            if not isinstance(channels, list) or not channels:
                legacy = config.get("channel")
                channels = [legacy] if legacy in ("qq", "wechat", "wecom_bot", "all") else ["qq"]
            self._channels = self._normalize_channels(channels)
            self._wecom_webhook = str(config.get("wecom_webhook") or "").strip()
            self._only_when_none_passed = bool(config.get("only_when_none_passed", True))
            scope = config.get("notify_scope")
            self._notify_scope = list(scope) if isinstance(scope, list) and scope else ["rule", "filter"]
            self._dedupe_days = self._to_int(config.get("dedupe_days"), 30, 1, 365)
            self._max_items = self._to_int(config.get("max_items"), 10, 1, 50)
            self._history_days = self._to_int(config.get("history_days"), 30, 1, 365)
            self.update_config({
                "enabled": self._enabled,
                "channels": self._channels,
                "wecom_webhook": self._wecom_webhook,
                "only_when_none_passed": self._only_when_none_passed,
                "notify_scope": self._notify_scope,
                "dedupe_days": str(self._dedupe_days),
                "max_items": str(self._max_items),
                "history_days": str(self._history_days),
            })
            # 配置变更后立即按新的保存天数清理历史
            self._prune_history()

        # 无论是否启用都安装钩子，包装器内部按启用状态放行
        if _install_runtime_patch():
            state = getattr(SubscriptionActivityRun, _STATE_ATTR, None)
            if state is not None:
                state["instance"] = self

        if self._enabled:
            logger.info(
                f"{self.LOG_TAG}已启用，渠道：{self._channel_labels(self._channels)}，"
                f"提醒原因：{self._notify_scope}，同一资源去重：{self._dedupe_days} 天"
            )
            if "wecom_bot" in self._channels and not self._wecom_webhook:
                logger.warning(f"{self.LOG_TAG}已选择「企微群机器人」但未填写 Webhook 地址，该渠道会被跳过")

    def get_state(self) -> bool:
        return self._enabled

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        return []

    def get_service(self) -> List[Dict[str, Any]]:
        return []

    def stop_service(self):
        # 摘除实例引用，钩子自动放行
        if SubscriptionActivityRun is not None:
            state = getattr(SubscriptionActivityRun, _STATE_ATTR, None)
            if state is not None:
                state["instance"] = None

    @staticmethod
    def _to_int(value: Any, default: int, minimum: int, maximum: int) -> int:
        """把表单文本转换为限定范围内的整数。"""
        try:
            number = int(value)
        except (TypeError, ValueError):
            return default
        return max(minimum, min(maximum, number))

    @staticmethod
    def _normalize_channels(channels: List[Any]) -> List[str]:
        """去重并只保留受支持的渠道值。"""
        allowed = set(_CHANNEL_LABELS)
        result = [str(item) for item in channels if str(item) in allowed]
        return result or ["qq"]

    @staticmethod
    def _channel_labels(channels: List[str]) -> str:
        """把渠道值转换为展示文本。"""
        return "、".join(_CHANNEL_LABELS.get(item, item) for item in channels)

    def flush_rejections(self, run: Any) -> None:
        """在一轮订阅搜索结束后，把新增的被拦截资源汇总成一条通知。"""
        if not self._enabled or getattr(run, "kind", "") != "search":
            return
        snapshot = run.snapshot()
        # 有资源已经通过规则或已提交下载时，下载链路并未被规则整体拦截，不再单独提醒
        counts = snapshot.counts or {}
        if self._only_when_none_passed and (
            counts.get("qualified", 0) or counts.get("submitted", 0)
        ):
            return

        rejected = []
        for resource in self._detail_resources(snapshot):
            if str(resource.get("decision")) != "rejected":
                continue
            reason = str(resource.get("reason") or REASON_FILTER_FALLBACK)
            if not self._reason_enabled(reason):
                continue
            resource_id = str(resource.get("resource_id") or "")
            if not resource_id:
                continue
            rejected.append({
                "id": resource_id,
                "title": str(resource.get("title") or "未知资源"),
                "site": str(resource.get("site") or ""),
                "reason": reason,
            })
        if not rejected:
            return

        subscribe = getattr(run, "subscribe", None)
        subscribe_key = _subscribe_key(subscribe)
        notified = self._load_notified()
        now = time.time()
        ttl = max(1, self._dedupe_days) * 86400
        notified = {
            str(key): stamp
            for key, stamp in notified.items()
            if isinstance(stamp, (int, float)) and now - float(stamp) < ttl
        }

        fresh = []
        for item in rejected:
            dedupe_key = f"{subscribe_key}:{item['id']}"
            if dedupe_key in notified:
                continue
            notified[dedupe_key] = now
            fresh.append(item)
        if not fresh:
            return

        self._save_notified(notified)
        fresh.sort(key=lambda item: (item["site"], item["title"]))
        self._notify(subscribe, fresh)

    @staticmethod
    def _detail_resources(snapshot: Any) -> List[Dict[str, Any]]:
        """从订阅活动快照中取出有界资源明细。"""
        details = getattr(snapshot, "details", None)
        if not isinstance(details, dict):
            return []
        resources = details.get("resources")
        return [item for item in resources if isinstance(item, dict)] if isinstance(resources, list) else []

    def _reason_enabled(self, reason: str) -> bool:
        """判断当前拦截原因是否在用户选择的提醒范围内。"""
        scope = self._notify_scope or []
        if reason == REASON_SCOPE:
            return "best_version" in scope
        if reason == REASON_RULE:
            return "rule" in scope
        # 季/集范围、缺失范围等订阅范围类拦截与下载规则无关，不提醒
        if reason == "季、集范围不符合订阅" or "不在缺失范围" in reason:
            return False
        if "不符合" in reason:
            return "filter" in scope
        # 未识别的原因默认不提醒，避免把无关拦截当成规则拦截
        return False

    def _load_notified(self) -> Dict[str, float]:
        """读取已提醒记录，异常时按空记录处理。"""
        data = self.get_data("notified_resources")
        if not isinstance(data, dict):
            return {}
        return {
            str(key): value
            for key, value in data.items()
            if isinstance(value, (int, float))
        }

    def _save_notified(self, data: Dict[str, float]) -> None:
        """裁剪并保存已提醒记录。"""
        if len(data) > _MAX_NOTIFIED:
            data = dict(sorted(data.items(), key=lambda item: item[1], reverse=True)[:_MAX_NOTIFIED])
        self.save_data("notified_resources", data)

    def get_api(self) -> List[Dict[str, Any]]:
        """返回插件 API 列表。"""
        return [
            {
                "path": "/clear",
                "endpoint": self.clear_cache,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "删除选中的通知记录并清除对应去重缓存",
            },
            {
                "path": "/push",
                "endpoint": self.re_push,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "把选中的通知记录按当前渠道再推送一次",
            },
        ]

    def clear_cache(self, payload: Optional[Dict[str, Any]] = Body(default=None)) -> Dict[str, Any]:
        """删除详情页记录。

        传入 ids 时只删除选中的记录，并同步清除这些记录对应资源的去重缓存，
        删除后同一资源可以再次提醒；不传 ids（或传空列表）时清空全部记录与缓存。
        """
        raw_ids = payload.get("ids") if isinstance(payload, dict) else None
        record_ids = [str(item) for item in raw_ids] if isinstance(raw_ids, (list, tuple)) else []
        record_ids = [item for item in record_ids if item]
        try:
            with _HISTORY_LOCK:
                if not record_ids:
                    self.del_data("notify_history")
                    self.del_data("notified_resources")
                    logger.info(f"{self.LOG_TAG}已清除全部通知记录与去重缓存")
                    return {"success": True, "removed": 0, "dedupe_cleared": 0, "cleared": True}

                targets = set(record_ids)
                kept: List[Dict[str, Any]] = []
                removed: List[Dict[str, Any]] = []
                for item in self._load_history():
                    if str(item.get("id") or "") in targets:
                        removed.append(item)
                    else:
                        kept.append(item)
                if not removed:
                    return {"success": False, "message": "选中的记录已不存在，请刷新页面重试"}
                self.save_data("notify_history", kept)
                dedupe_cleared = self._forget_notified(removed)
            logger.info(
                f"{self.LOG_TAG}已删除 {len(removed)} 条通知记录，"
                f"同步清除 {dedupe_cleared} 条去重缓存"
            )
            return {"success": True, "removed": len(removed), "dedupe_cleared": dedupe_cleared}
        except Exception as error:
            logger.error(f"{self.LOG_TAG}删除通知记录失败：{error}")
            return {"success": False, "message": str(error)}

    def _forget_notified(self, records: List[Dict[str, Any]]) -> int:
        """按被删除的记录清除去重缓存，返回清除的条数。"""
        data = self._load_notified()
        if not data:
            return 0
        removed = 0
        for record in records:
            subscribe_key = str(record.get("subscribe_key") or "")
            resource_ids = record.get("resource_ids")
            if not subscribe_key or not isinstance(resource_ids, list):
                continue
            for resource_id in resource_ids:
                dedupe_key = f"{subscribe_key}:{resource_id}"
                if dedupe_key in data:
                    del data[dedupe_key]
                    removed += 1
        if removed:
            self._save_notified(data)
        return removed

    def _notify(self, subscribe: Any, items: List[Dict[str, Any]]) -> None:
        """汇总为一条消息推送，异步执行避免阻塞订阅搜索线程。"""
        name = getattr(subscribe, "name", None) or getattr(subscribe, "keyword", None) or "订阅"
        poster = getattr(subscribe, "poster", None)
        # 图片使用横版背景图（无背景图回退海报），避免竖版海报在图文卡片中被裁切
        image = getattr(subscribe, "backdrop", None) or poster

        text = self._format_body(items)
        resource_ids = [str(item.get("id")) for item in items if item.get("id")]

        threading.Thread(
            target=self._send_to_channels,
            args=(
                f"订阅规则拦截 · {name}",
                text,
                image,
                poster,
                name,
                len(items),
                _subscribe_key(subscribe),
                resource_ids,
            ),
            daemon=True,
            name="SubscribeRuleNotifier",
        ).start()

    def _format_body(self, items: List[Dict[str, Any]]) -> str:
        """拼装正文：原生无序列表 + 引用块，QQ 与企业微信的 Markdown 均能正常渲染。

        条目只保留「站点｜标题」，全部原因相同时合并成一行引用，
        避免手机端窄屏下每行都挂一段重复的长括号而被挤成多行。
        """
        total = len(items)
        shown = items[: self._max_items]
        reasons = {str(item.get("reason") or "") for item in shown}
        # 原因唯一且无截断时才合并，避免引用块与实际列出的条目对不上
        merged_reason = reasons.pop() if len(reasons) == 1 and total == len(shown) else ""

        lines = [f"本轮找到 {total} 个匹配资源，均未命中下载规则：", ""]
        for item in shown:
            site = str(item.get("site") or "").strip()
            title = str(item.get("title") or "").strip()
            line = f"- {site}｜{title}" if site else f"- {title}"
            if not merged_reason:
                reason = str(item.get("reason") or "")
                line += f"〔{_REASON_SHORT.get(reason, reason)}〕"
            lines.append(line)
        if total > len(shown):
            lines.append(f"- 另有 {total - len(shown)} 个资源未列出")

        lines.append("")
        if merged_reason:
            lines.append(f"> 拦截原因：{merged_reason}")
        lines.append(f"> 同一资源 {self._dedupe_days} 天内不再提醒")
        return "\n".join(lines)

    def _deliver(self, title: str, text: str, image: Optional[str],
                 poster: Optional[str]) -> List[str]:
        """按当前配置的渠道投递一条消息，返回错误描述列表（空表示全部成功）。"""
        selected = self._normalize_channels(self._channels)
        send_web = "web" in selected
        send_webhook = "wecom_bot" in selected
        if "all" in selected:
            external_channels: List[Optional[NotificationChannel]] = [None]
        else:
            external_channels = [
                channel for flag, channel in (
                    ("qq", NotificationChannel.QQ),
                    ("wechat", NotificationChannel.Wechat),
                ) if flag in selected
            ]
        if not send_web and not send_webhook and not external_channels:
            external_channels = [NotificationChannel.QQ]

        errors: List[str] = []
        if send_webhook:
            try:
                self._send_wecom_webhook(title, text, image or poster)
            except Exception as error:
                errors.append(f"{_CHANNEL_LABELS['wecom_bot']}: {error}")
                logger.error(f"{self.LOG_TAG}通过 {_CHANNEL_LABELS['wecom_bot']} 发送提醒失败：{error}")
        # 只有显式选择「MP 通知中心」时才写入站内通知历史
        for external_channel in external_channels:
            try:
                self._post(title, text, image, external_channel, False)
            except Exception as error:
                label = external_channel.value if external_channel else "所有已启用渠道"
                errors.append(f"{label}: {error}")
                logger.error(f"{self.LOG_TAG}通过 {label} 发送提醒失败：{error}")
        if send_web:
            try:
                self._post(title, text, image, NotificationChannel.Web, True)
            except Exception as error:
                errors.append(f"MP 通知中心: {error}")
                logger.error(f"{self.LOG_TAG}写入 MP 通知中心失败：{error}")
        return errors

    def _send_to_channels(self, title: str, text: str, image: Optional[str],
                          poster: Optional[str], subscription: str, count: int,
                          subscribe_key: str, resource_ids: List[str]) -> None:
        """按选择的多渠道推送，并只写入一条详情页记录。"""
        selected = self._normalize_channels(self._channels)
        errors = self._deliver(title, text, image, poster)

        status = "failed" if errors else "success"
        if status == "success":
            logger.info(f"{self.LOG_TAG}已发送提醒：{title}（{self._channel_labels(selected)}）")
        self._record_history(
            subscription,
            count,
            text,
            status,
            "; ".join(errors) if errors else None,
            self._channel_labels(selected),
            poster,
            subscribe_key,
            resource_ids,
        )

    def re_push(self, payload: Optional[Dict[str, Any]] = Body(default=None)) -> Dict[str, Any]:
        """把选中的历史记录按当前渠道设置再推送一次。

        只重发消息本身：不新增通知记录、不改动去重缓存。发送放后台线程执行，
        12 秒内跑完就直接返回结果，否则返回「已提交」，避免页面长时间转圈。
        """
        raw_ids = payload.get("ids") if isinstance(payload, dict) else None
        record_ids = [str(item) for item in raw_ids] if isinstance(raw_ids, (list, tuple)) else []
        record_ids = [item for item in record_ids if item]
        if not record_ids:
            return {"success": False, "message": "请先勾选要推送的记录"}
        if len(record_ids) > _MAX_REPUSH:
            return {"success": False, "message": f"一次最多推送 {_MAX_REPUSH} 条记录"}

        targets = set(record_ids)
        records = [
            item for item in self._ensure_history_ids()
            if str(item.get("id") or "") in targets
        ]
        if not records:
            return {"success": False, "message": "选中的记录已不存在，请刷新页面重试"}
        channels = self._normalize_channels(self._channels)
        if channels == ["wecom_bot"] and not self._wecom_webhook:
            return {"success": False, "message": "已选「企微群机器人」但未填写 Webhook 地址"}

        result: Dict[str, Any] = {}
        done = threading.Event()

        def worker() -> None:
            try:
                result.update(self._push_records(records))
            except Exception as error:  # 后台线程里的异常不能抛回请求
                result["error"] = str(error)
            finally:
                done.set()

        threading.Thread(target=worker, daemon=True, name="SubscribeRuleNotifierPush").start()
        if not done.wait(_REPUSH_WAIT):
            logger.info(f"{self.LOG_TAG}重新推送 {len(records)} 条记录已转入后台发送")
            return {
                "success": True,
                "pending": True,
                "message": f"已提交 {len(records)} 条，正在后台推送",
            }

        if result.get("error"):
            logger.error(f"{self.LOG_TAG}重新推送失败：{result['error']}")
            return {"success": False, "message": str(result["error"])}

        sent = int(result.get("sent") or 0)
        failed = int(result.get("failed") or 0)
        detail = "；".join(result.get("errors") or [])
        if sent and not failed:
            logger.info(f"{self.LOG_TAG}已重新推送 {sent} 条记录（{self._channel_labels(channels)}）")
        elif failed:
            logger.warning(f"{self.LOG_TAG}重新推送：{sent} 条成功，{failed} 条失败：{detail}")
        if not sent:
            return {"success": False, "sent": 0, "failed": failed,
                    "message": (detail or "没有渠道接收这条消息")[:200]}
        return {
            "success": True,
            "sent": sent,
            "failed": failed,
            "message": f"已推送 {sent} 条" + (f"，失败 {failed} 条：{detail}" if failed else ""),
        }

    def _push_records(self, records: List[Dict[str, Any]]) -> Dict[str, Any]:
        """逐条重新投递，返回成功条数与失败明细。"""
        sent = 0
        failed: List[str] = []
        for item in records:
            name = str(item.get("subscription") or "订阅")
            text = str(item.get("text") or "")
            poster = item.get("poster") if isinstance(item.get("poster"), str) else None
            # 记录里只存了竖版海报，重推时同时用作图文封面
            errors = self._deliver(f"订阅规则拦截 · {name}", text, poster, poster)
            if errors:
                failed.append(f"{name}（{'; '.join(errors)}）")
            else:
                sent += 1
        return {"sent": sent, "failed": len(failed), "errors": failed}

    def _post(self, title: str, text: str, image: Optional[str],
              channel: Optional[NotificationChannel], save_history: bool) -> None:
        """向单个渠道投递一条消息，图片作为图文封面（与 MP 订阅消息一致）。"""
        kwargs: Dict[str, Any] = {
            "channel": channel,
            "mtype": MessageType.Subscribe,
            "title": title,
            "text": text,
            "save_history": save_history,
        }
        if isinstance(image, str) and image.startswith(("http://", "https://")):
            kwargs["image"] = image
        self.post_message(**kwargs)

    def _send_wecom_webhook(self, title: str, text: str, image: Optional[str]) -> None:
        """通过企业微信群机器人 Webhook 推送 Markdown 消息。

        群机器人只校验 Webhook 地址里的 key，不校验出口 IP，动态公网 IP 也能直接用，
        也不需要配置企业微信应用。正文上限 4096 字节，超出按字节截断；封面图另发一条
        图片消息，失败只记日志，不影响文字提醒。
        """
        webhook = (self._wecom_webhook or "").strip()
        if not webhook.startswith(("http://", "https://")):
            raise ValueError("未在插件设置中填写企微群机器人 Webhook 地址")
        content = self._clip_bytes(f"**{title}**\n{text}", 4000)
        self._wecom_post(webhook, {"msgtype": "markdown", "markdown": {"content": content}})
        if isinstance(image, str) and image.startswith(("http://", "https://")):
            try:
                self._send_wecom_image(webhook, image)
            except Exception as error:
                logger.warning(f"{self.LOG_TAG}企微群机器人封面图发送失败（文字提醒已送达）：{error}")

    @staticmethod
    def _clip_bytes(text: str, limit: int) -> str:
        """按 UTF-8 字节数截断，避免中文把企微 4096 字节上限撑爆。"""
        raw = text.encode("utf-8")
        if len(raw) <= limit:
            return text
        return raw[:limit].decode("utf-8", "ignore").rstrip() + "…"

    def _send_wecom_image(self, webhook: str, image: str) -> None:
        """下载封面图后以 base64 图片消息补发，超过 2MB 或不是图片则跳过。"""
        request = urllib.request.Request(image, headers={"User-Agent": _UA})
        with urllib.request.urlopen(request, timeout=20) as response:
            content_type = (response.headers.get("Content-Type") or "").lower()
            raw = response.read()
        if not raw:
            return
        if content_type and not content_type.startswith("image/"):
            logger.info(f"{self.LOG_TAG}封面图类型为 {content_type}，跳过图片消息")
            return
        if len(raw) > 2 * 1024 * 1024:
            logger.info(f"{self.LOG_TAG}封面图 {len(raw) // 1024}KB 超过企微 2MB 限制，跳过图片消息")
            return
        self._wecom_post(webhook, {
            "msgtype": "image",
            "image": {
                "base64": base64.b64encode(raw).decode("ascii"),
                "md5": hashlib.md5(raw).hexdigest(),
            },
        })

    @staticmethod
    def _wecom_post(webhook: str, payload: Dict[str, Any]) -> None:
        """POST JSON 到群机器人，errcode 非 0 视为失败。只用标准库，不引入额外依赖。"""
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            webhook, data=body, method="POST",
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": _UA,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                raw = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"HTTP {error.code} {error.reason}") from error
        except urllib.error.URLError as error:
            raise RuntimeError(f"网络异常：{error.reason}") from error
        try:
            data = json.loads(raw)
        except ValueError:
            raise RuntimeError("返回内容不是 JSON，请确认 Webhook 地址是否正确") from None
        if isinstance(data, dict) and data.get("errcode"):
            detail = f"{data.get('errcode')} {data.get('errmsg') or ''}".strip()
            raise RuntimeError(f"企微返回错误 {detail}")

    def _history_ttl(self) -> int:
        """详情页通知记录的有效期（秒）。"""
        return max(1, self._history_days) * 86400

    def _load_history(self) -> List[Dict[str, Any]]:
        """读取通知记录并顺带清理超过保存天数的条目。"""
        data = self.get_data("notify_history")
        if not isinstance(data, list):
            return []
        now = time.time()
        ttl = self._history_ttl()
        return [
            item
            for item in data
            if isinstance(item, dict)
            and isinstance(item.get("time"), (int, float))
            and now - float(item["time"]) < ttl
        ]

    def _prune_history(self) -> None:
        """按保存天数清理持久化的通知记录。"""
        try:
            data = self.get_data("notify_history")
            if not isinstance(data, list):
                return
            kept = self._load_history()[-_MAX_HISTORY:]
            if len(kept) != len(data):
                self.save_data("notify_history", kept)
        except Exception as error:
            logger.error(f"{self.LOG_TAG}清理通知历史失败：{error}")

    def _record_history(self, subscription: str, count: int, text: str,
                        status: str, error_message: Optional[str],
                        channels: str, poster: Optional[str],
                        subscribe_key: str = "", resource_ids: Optional[List[str]] = None) -> None:
        """追加一条通知记录，受并发锁保护并裁剪条数。

        记录的 id 用于详情页多选删除；subscribe_key + resource_ids 让删除记录时
        能精确定位并清除对应的去重缓存，不必清空全部缓存。
        """
        try:
            with _HISTORY_LOCK:
                history = self._load_history()
                history.append({
                    "id": uuid.uuid4().hex[:12],
                    "time": time.time(),
                    "subscription": subscription,
                    "count": int(count),
                    "text": text,
                    "status": status,
                    "error": error_message,
                    "channels": channels,
                    "poster": poster if isinstance(poster, str) else None,
                    "subscribe_key": subscribe_key,
                    "resource_ids": list(resource_ids or []),
                })
                history = history[-_MAX_HISTORY:]
                self.save_data("notify_history", history)
        except Exception as error:
            logger.error(f"{self.LOG_TAG}记录通知历史失败：{error}")

    def _ensure_history_ids(self) -> List[Dict[str, Any]]:
        """为旧版本写入的记录补发 id，保证详情页可以勾选删除。"""
        with _HISTORY_LOCK:
            history = self._load_history()
            changed = False
            for item in history:
                if not str(item.get("id") or ""):
                    item["id"] = uuid.uuid4().hex[:12]
                    changed = True
            if changed:
                self.save_data("notify_history", history)
        return history

    def get_page(self) -> List[dict]:
        """渲染详情页：展示最近的通知推送记录，支持勾选后删除。"""
        history = sorted(self._ensure_history_ids(), key=lambda item: item["time"], reverse=True)
        total = len(history)
        success = sum(1 for item in history if item.get("status") == "success")
        latest = (
            datetime.fromtimestamp(history[0]["time"]).strftime("%Y-%m-%d %H:%M")
            if history else "暂无记录"
        )

        rows = []
        for item in history:
            failed = item.get("status") != "success"
            poster = item.get("poster")
            if isinstance(poster, str) and poster.startswith(("http://", "https://")):
                poster_cell: Dict[str, Any] = {
                    "component": "VImg",
                    "props": {
                        "src": poster,
                        "width": 60,
                        "height": 90,
                        "cover": True,
                        "rounded": "md",
                        "class": "bg-grey-lighten-3",
                        "style": {"width": "60px", "height": "90px"},
                    },
                }
            else:
                poster_cell = {
                    "component": "div",
                    "props": {"class": "d-flex align-center justify-center bg-grey-lighten-3 "
                                               "rounded text-medium-emphasis",
                              "style": {"width": "60px", "height": "90px", "fontSize": "11px"}},
                    "text": "无图",
                }

            meta: List[Dict[str, Any]] = [
                {
                    "component": "VChip",
                    "props": {"size": "x-small", "variant": "flat", "rounded": "pill",
                              "color": "error" if failed else "success"},
                    "text": "失败" if failed else "成功",
                },
                {
                    "component": "span",
                    "props": {"style": {"fontSize": "13px", "fontWeight": "500"}},
                    "text": item.get("subscription") or "订阅",
                },
                {
                    "component": "span",
                    "props": {"class": "text-medium-emphasis", "style": {"fontSize": "12px"}},
                    "text": f"命中 {item.get('count', 0)} 条",
                },
            ]
            if item.get("channels"):
                meta.append({
                    "component": "span",
                    "props": {"class": "text-medium-emphasis", "style": {"fontSize": "12px"}},
                    "text": item.get("channels"),
                })

            record_id = str(item.get("id") or "")
            check_cell: Dict[str, Any] = {
                "component": "div",
                "props": {"class": "srn-check"},
                "html": (
                    f'<input type="checkbox" class="srn-cb" data-id="{record_id}" '
                    f"onclick=\"__srn.toggle(this,'{record_id}')\">"
                ) if record_id else "",
            }

            rows.append({
                "component": "VCard",
                "props": {"variant": "flat", "rounded": "lg", "class": "mb-3 srn-row",
                          "data-id": record_id,
                          "data-status": "failed" if failed else "success",
                          "data-time": str(item["time"]),
                          "style": {"border": "1px solid rgba(0, 0, 0, 0.08)"}},
                "content": [{
                    "component": "VCardText",
                    "props": {"class": "pa-3"},
                    "content": [{
                        "component": "VRow",
                        "props": {"no-gutters": True, "align": "start"},
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": "auto", "class": "pr-1 py-1"},
                                "content": [check_cell],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": "auto", "class": "pr-3 py-1"},
                                "content": [poster_cell],
                            },
                            {
                                "component": "VCol",
                                "props": {"class": "py-1"},
                                "content": [
                                    {
                                        "component": "div",
                                        "props": {"class": "d-flex flex-wrap align-center",
                                                  "style": {"gap": "8px"}},
                                        "content": meta + [
                                            {
                                                "component": "span",
                                                "props": {"class": "text-medium-emphasis",
                                                          "style": {"fontSize": "12px"}},
                                                "text": datetime.fromtimestamp(
                                                    item["time"]).strftime("%Y-%m-%d %H:%M:%S"),
                                            }
                                        ],
                                    },
                                    {
                                        "component": "div",
                                        "props": {
                                            "class": "text-medium-emphasis mt-2",
                                            "style": {"fontSize": "13px", "whiteSpace": "pre-wrap",
                                                      "overflowWrap": "anywhere", "lineHeight": "1.5",
                                                      "maxHeight": "180px", "overflow": "auto"},
                                        },
                                        "text": item.get("error") or (item.get("text") or ""),
                                    },
                                ],
                            },
                        ],
                    }],
                }],
            })

        # 空态由工具条区块里的占位提示负责，这里不再插入占位行

        # 工具条与空态始终下发，删除后由脚本直接改 DOM，避免整页刷新
        hide = ' style="display:none"'
        show = ' style="display:block"'
        bar_style = "" if history else hide
        tip_style = "" if history else hide
        empty_style = hide if history else show
        toolbar_blocks: List[Dict[str, Any]] = [
            {
                "component": "div",
                "html": (
                    f"<style>{_PAGE_CSS}</style>"
                    f'<div class="srn-bar"{bar_style}>'
                    '<label class="srn-all">'
                    '<input type="checkbox" id="srn-all" class="srn-cb" onclick="__srn.all(this)">'
                    "<span>全选</span></label>"
                    '<span class="srn-count" id="srn-count">未选择</span>'
                    '<span class="srn-gap"></span>'
                    '<button type="button" id="srn-push" class="srn-btn srn-primary" disabled '
                    'onclick="__srn.push(this)"><span class="srn-txt">推送选中</span></button>'
                    '<button type="button" id="srn-delete" class="srn-btn srn-danger" disabled '
                    'onclick="__srn.del(this)"><span class="srn-txt">删除选中</span></button>'
                    '<button type="button" id="srn-clear" class="srn-btn srn-ghost" '
                    'onclick="__srn.clearAll(this)">全部清除</button>'
                    "</div>"
                    f'<div class="srn-tip" id="srn-tip"{tip_style}>'
                    "勾选记录后可点「推送选中」把这条消息按当前渠道再发一次（用来测 Webhook）；"
                    "「删除选中」只删勾选的记录并清除对应去重缓存，这些资源之后可以再次提醒；"
                    "「全部清除」才会清空全部记录与缓存。</div>"
                    f'<div class="srn-empty" id="srn-empty"{empty_style}>'
                    "暂无通知记录</div>"
                ),
            }
        ]

        # 插件页只能下发组件树，交互逻辑靠这段脚本挂到全局对象上：
        # 用一个加载失败的占位图触发 onerror，页面渲染完成即执行一次
        boot_block = {
            "component": "div",
            "html": (
                '<img src="srn-boot.png" alt="" style="display:none" '
                f'onerror="window.__srn||(window.__srn={_escape_attr(_PAGE_JS)})">'
            ),
        }

        return [
            {
                "component": "VRow",
                "props": {"class": "ma-0"},
                "content": [
                    {
                        "component": "VCol",
                        "props": {"cols": 12, "class": "pa-0"},
                        "content": [
                            boot_block,
                            {
                                "component": "VCard",
                                "props": {"variant": "tonal", "rounded": "lg", "class": "mb-4"},
                                "content": [
                                    {
                                        "component": "VCardText",
                                        "props": {"class": "pa-3"},
                                        "content": [
                                            {
                                                "component": "VRow",
                                                "props": {"no-gutters": True, "align": "center"},
                                                "content": [
                                                    {
                                                        "component": "VCol",
                                                        "props": {"cols": 4, "md": 2},
                                                        "content": [
                                                            {"component": "div",
                                                             "props": {"class": "text-medium-emphasis",
                                                                       "style": {"fontSize": "12px"}},
                                                             "text": "通知总数"},
                                                            {"component": "div",
                                                             "props": {"id": "srn-stat-total",
                                                                       "style": {"fontSize": "20px",
                                                                                 "fontWeight": "500"}},
                                                             "text": str(total)},
                                                        ],
                                                    },
                                                    {
                                                        "component": "VCol",
                                                        "props": {"cols": 4, "md": 2},
                                                        "content": [
                                                            {"component": "div",
                                                             "props": {"class": "text-medium-emphasis",
                                                                       "style": {"fontSize": "12px"}},
                                                             "text": "发送成功"},
                                                            {"component": "div",
                                                             "props": {"id": "srn-stat-success",
                                                                       "style": {"fontSize": "20px",
                                                                                 "fontWeight": "500"}},
                                                             "text": str(success)},
                                                        ],
                                                    },
                                                    {
                                                        "component": "VCol",
                                                        "props": {"cols": 4, "md": 3},
                                                        "content": [
                                                            {"component": "div",
                                                             "props": {"class": "text-medium-emphasis",
                                                                       "style": {"fontSize": "12px"}},
                                                             "text": "最近推送"},
                                                            {"component": "div",
                                                             "props": {"id": "srn-stat-latest",
                                                                       "style": {"fontSize": "14px",
                                                                                 "fontWeight": "500"}},
                                                             "text": latest},
                                                        ],
                                                    },
                                                    {
                                                        "component": "VCol",
                                                        "props": {"cols": 12, "md": 5,
                                                                  "class": "d-flex flex-wrap align-center "
                                                                           "justify-md-end mt-3 mt-md-0"},
                                                        "content": [
                                                            {"component": "div",
                                                             "props": {"class": "text-medium-emphasis",
                                                                       "style": {"fontSize": "12px"}},
                                                             "text": "保存天数可在插件设置中修改"},
                                                        ],
                                                    },
                                                ],
                                            }
                                        ],
                                    },
                                ],
                            },
                            *toolbar_blocks,
                            *rows,
                        ],
                    },
                ],
            }
        ]

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        return [
            {
                "component": "VForm",
                "content": [
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {"model": "enabled", "label": "启用插件"},
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 8},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "only_when_none_passed",
                                            "label": "仅全部未通过时提醒",
                                            "hint": "本轮有资源成功通过规则并进入下载时不提醒",
                                            "persistent-hint": True,
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12},
                                "content": [
                                    {
                                        "component": "VSelect",
                                        "props": {
                                            "multiple": True,
                                            "chips": True,
                                            "model": "channels",
                                            "label": "通知渠道（可多选）",
                                            "hint": "QQ、企业微信应用、企微群机器人、MP 通知中心；"
                                                    "「企微群机器人」需要在下方填写 Webhook 地址",
                                            "persistent-hint": True,
                                            "items": [
                                                {"title": "QQ", "value": "qq"},
                                                {"title": "企业微信应用", "value": "wechat"},
                                                {"title": "企微群机器人（Webhook）", "value": "wecom_bot"},
                                                {"title": "MP 通知中心", "value": "web"},
                                                {"title": "所有已启用渠道", "value": "all"},
                                            ],
                                        },
                                    }
                                ],
                            }
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "wecom_webhook",
                                            "label": "企微群机器人 Webhook 地址",
                                            "placeholder": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxxxxxxx",
                                            "clearable": True,
                                            "prepend-inner-icon": "mdi-link-variant",
                                            "hint": "企业微信群 → 右上角设置 → 群机器人 → 添加机器人 → 复制 Webhook 地址。"
                                                    "群机器人不校验出口 IP，动态公网 IP 也能直接推送；"
                                                    "该渠道不包含在「所有已启用渠道」里，需要单独勾选",
                                            "persistent-hint": True,
                                        },
                                    }
                                ],
                            }
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12},
                                "content": [
                                    {
                                        "component": "VSelect",
                                        "props": {
                                            "multiple": True,
                                            "chips": True,
                                            "clearable": True,
                                            "model": "notify_scope",
                                            "label": "提醒的拦截原因",
                                            "items": [
                                                {"title": "优先级过滤规则", "value": "rule"},
                                                {"title": "订阅筛选条件", "value": "filter"},
                                                {"title": "洗版/升级范围", "value": "best_version"},
                                            ],
                                        },
                                    }
                                ],
                            }
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "dedupe_days",
                                            "label": "同一资源去重天数",
                                            "placeholder": "30",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "max_items",
                                            "label": "单条通知最多列出资源数",
                                            "placeholder": "10",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "history_days",
                                            "label": "详情页记录保存天数",
                                            "placeholder": "30",
                                            "hint": "超过保存天数的推送记录会自动清理",
                                            "persistent-hint": True,
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12},
                                "content": [
                                    {
                                        "component": "VAlert",
                                        "props": {
                                            "type": "info",
                                            "variant": "tonal",
                                            "text": "插件只在订阅自动搜索时判断：匹配到订阅资源、但被过滤规则或订阅筛选条件拦截，"
                                                    "且本轮没有任何资源通过时，发送一条提醒。同一订阅的同一条资源在去重天数内只提醒一次。"
                                                    "「洗版/升级范围」默认关闭，避免洗版订阅因优先级未达标的正常拦截反复提醒。",
                                        },
                                    }
                                ],
                            }
                        ],
                    },
                ],
            }
        ], {
            "enabled": False,
            "channels": ["qq"],
            "wecom_webhook": "",
            "only_when_none_passed": True,
            "notify_scope": ["rule", "filter"],
            "dedupe_days": "30",
            "max_items": "10",
            "history_days": "30",
        }
