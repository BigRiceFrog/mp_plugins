"""
订阅规则拦截提醒

订阅自动搜索已经找到匹配资源，但资源被 MoviePilot 的过滤规则或订阅筛选条件拦截、
没有自动下载时，通过企业微信发送提醒。同一条资源在去重周期内只提醒一次，避免
定时搜索反复打扰。

实现说明：MoviePilot 的订阅搜索本身已在「订阅活动」中记录每条被拒绝的资源及其原因
（优先级过滤规则 / 订阅筛选条件 / 洗版升级范围）。这里只包装订阅活动的收尾方法，
在一轮订阅搜索结束时读取这份结果并汇总提醒，不重复执行过滤，也不改动搜索链路。
"""

import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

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
# 通知记录并发写入锁
_HISTORY_LOCK = threading.RLock()
# 通知渠道展示名
_CHANNEL_LABELS = {
    "qq": "QQ",
    "wechat": "企业微信",
    "web": "MP 通知中心",
    "all": "所有已启用渠道",
}
# 拦截原因的短标签：手机端窄屏下，逐条附带完整原因会把条目挤成多行
_REASON_SHORT = {
    REASON_RULE: "优先级",
    REASON_SCOPE: "洗版",
    REASON_FILTER_FALLBACK: "筛选",
}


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
    plugin_desc = "订阅搜索找到匹配资源、但被过滤规则拦截未下载时，通过 QQ、企业微信或 MP 通知中心提醒；插件详情页可查看推送记录，同一资源不会反复打扰。"
    # 插件图标
    plugin_icon = "QQ_A.png"
    # 插件版本
    plugin_version = "1.0.4"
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
    # 通知渠道：qq=QQ，wechat=企业微信，web=MP 通知中心，all=所有已启用渠道
    _channels: List[str] = ["qq"]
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
                channels = [legacy] if legacy in ("qq", "wechat", "all") else ["qq"]
            self._channels = self._normalize_channels(channels)
            self._only_when_none_passed = bool(config.get("only_when_none_passed", True))
            scope = config.get("notify_scope")
            self._notify_scope = list(scope) if isinstance(scope, list) and scope else ["rule", "filter"]
            self._dedupe_days = self._to_int(config.get("dedupe_days"), 30, 1, 365)
            self._max_items = self._to_int(config.get("max_items"), 10, 1, 50)
            self._history_days = self._to_int(config.get("history_days"), 30, 1, 365)
            self.update_config({
                "enabled": self._enabled,
                "channels": self._channels,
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
        subscribe_key = (
            getattr(subscribe, "activity_key", None)
            or f"id:{getattr(subscribe, 'id', '')}"
        )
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
                "summary": "清除通知记录与去重缓存",
            }
        ]

    def clear_cache(self) -> Dict[str, Any]:
        """清除详情页全部通知记录与已提醒去重缓存，清空后同一资源可再次提醒。"""
        try:
            with _HISTORY_LOCK:
                self.del_data("notify_history")
            self.del_data("notified_resources")
            logger.info(f"{self.LOG_TAG}已清除通知记录与去重缓存")
            return {"success": True}
        except Exception as error:
            logger.error(f"{self.LOG_TAG}清除缓存失败：{error}")
            return {"success": False, "message": str(error)}

    def _notify(self, subscribe: Any, items: List[Dict[str, Any]]) -> None:
        """汇总为一条消息推送，异步执行避免阻塞订阅搜索线程。"""
        name = getattr(subscribe, "name", None) or getattr(subscribe, "keyword", None) or "订阅"
        poster = getattr(subscribe, "poster", None)
        # 图片使用横版背景图（无背景图回退海报），避免竖版海报在图文卡片中被裁切
        image = getattr(subscribe, "backdrop", None) or poster

        text = self._format_body(items)

        threading.Thread(
            target=self._send_to_channels,
            args=(
                f"订阅规则拦截 · {name}",
                text,
                image,
                poster,
                name,
                len(items),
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

    def _send_to_channels(self, title: str, text: str, image: Optional[str],
                          poster: Optional[str], subscription: str, count: int) -> None:
        """按选择的多渠道推送，并只写入一条详情页记录。"""
        selected = self._normalize_channels(self._channels)
        send_web = "web" in selected
        if "all" in selected:
            external_channels: List[Optional[NotificationChannel]] = [None]
        else:
            external_channels = [
                channel for flag, channel in (
                    ("qq", NotificationChannel.QQ),
                    ("wechat", NotificationChannel.Wechat),
                ) if flag in selected
            ]
        if not send_web and not external_channels:
            external_channels = [NotificationChannel.QQ]

        errors: List[str] = []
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
        )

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
                        channels: str, poster: Optional[str]) -> None:
        """追加一条通知记录，受并发锁保护并裁剪条数。"""
        try:
            with _HISTORY_LOCK:
                history = self._load_history()
                history.append({
                    "time": time.time(),
                    "subscription": subscription,
                    "count": int(count),
                    "text": text,
                    "status": status,
                    "error": error_message,
                    "channels": channels,
                    "poster": poster if isinstance(poster, str) else None,
                })
                history = history[-_MAX_HISTORY:]
                self.save_data("notify_history", history)
        except Exception as error:
            logger.error(f"{self.LOG_TAG}记录通知历史失败：{error}")

    def get_page(self) -> List[dict]:
        """渲染详情页：展示最近的通知推送记录。"""
        history = sorted(self._load_history(), key=lambda item: item["time"], reverse=True)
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

            rows.append({
                "component": "VCard",
                "props": {"variant": "flat", "rounded": "lg", "class": "mb-3",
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

        if not rows:
            rows = [{
                "component": "div",
                "props": {"class": "text-center text-medium-emphasis py-8"},
                "text": "暂无通知记录",
            }]

        return [
            {
                "component": "VRow",
                "props": {"class": "ma-0"},
                "content": [
                    {
                        "component": "VCol",
                        "props": {"cols": 12, "class": "pa-0"},
                        "content": [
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
                                                             "props": {"style": {"fontSize": "20px",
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
                                                             "props": {"style": {"fontSize": "20px",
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
                                                             "props": {"style": {"fontSize": "14px",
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
                                                            {
                                                                "component": "VBtn",
                                                                "props": {
                                                                    "size": "small",
                                                                    "variant": "tonal",
                                                                    "color": "error",
                                                                    "prepend-icon": "mdi-delete-outline",
                                                                    "class": "ml-md-3 mt-2 mt-md-0",
                                                                    "onclick": (
                                                                        "(function(){ "
                                                                        "if (window.__srnClearBound) { return } "
                                                                        "window.__srnClearBound = true; "
                                                                        "document.addEventListener('click', function(ev) { "
                                                                        "var t = ev.target; "
                                                                        "var btn = t && t.closest ? t.closest('button') : null; "
                                                                        "if (!btn) { return } "
                                                                        "var txt = btn.textContent || ''; "
                                                                        "if (txt.indexOf('清除缓存') < 0 "
                                                                        "&& txt.indexOf('再次点击确认清除') < 0 "
                                                                        "&& txt.indexOf('清除中') < 0 "
                                                                        "&& txt.indexOf('清除失败') < 0"
                                                                        " && txt.indexOf('接口未就绪') < 0) { return } "
                                                                        "ev.preventDefault(); ev.stopPropagation(); "
                                                                        "if (!window.MoviePilotAPI) { "
                                                                        "btn.innerHTML = '<span>接口未就绪，请刷新页面</span>'; return } "
                                                                        "var RESET = function() { "
                                                                        "btn.dataset.armed = '0'; btn.style.opacity = ''; "
                                                                        "btn.innerHTML = '<span>清除缓存</span>' }; "
                                                                        "if (btn.dataset.armed === '1') { "
                                                                        "if (window.__srnClearTimer) { clearTimeout(window.__srnClearTimer); "
                                                                        "window.__srnClearTimer = null } "
                                                                        "btn.dataset.armed = '0'; "
                                                                        "btn.setAttribute('disabled', 'disabled'); "
                                                                        "btn.style.opacity = '0.6'; "
                                                                        "btn.innerHTML = '<span>清除中…</span>'; "
                                                                        "window.MoviePilotAPI.post('plugin/SubscribeRuleNotifier/clear', {})"
                                                                        ".then(function(r) { "
                                                                        "if (r && r.success === false) { "
                                                                        "btn.removeAttribute('disabled'); "
                                                                        "btn.style.opacity = ''; "
                                                                        "btn.innerHTML = '<span>清除失败，点击重试</span>'; return } "
                                                                        "window.location.reload() })"
                                                                        ".catch(function(err) { console.error(err); "
                                                                        "btn.removeAttribute('disabled'); "
                                                                        "btn.style.opacity = ''; "
                                                                        "btn.innerHTML = '<span>清除失败，点击重试</span>' }) } "
                                                                        "else { "
                                                                        "btn.dataset.armed = '1'; btn.style.opacity = '0.75'; "
                                                                        "btn.innerHTML = '<span>再次点击确认清除</span>'; "
                                                                        "if (window.__srnClearTimer) { clearTimeout(window.__srnClearTimer) } "
                                                                        "window.__srnClearTimer = setTimeout(RESET, 5000) } }); })()"
                                                                    ),
                                                                },
                                                                "text": "清除缓存",
                                                            },
                                                        ],
                                                    },
                                                ],
                                            }
                                        ],
                                    },
                                ],
                            },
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
                                            "hint": "QQ、企业微信走外部推送；MP 通知中心写入站内通知历史；"
                                                    "选择「所有已启用渠道」时向所有已配置的外部渠道推送",
                                            "persistent-hint": True,
                                            "items": [
                                                {"title": "QQ", "value": "qq"},
                                                {"title": "企业微信", "value": "wechat"},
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
            "only_when_none_passed": True,
            "notify_scope": ["rule", "filter"],
            "dedupe_days": "30",
            "max_items": "10",
            "history_days": "30",
        }
