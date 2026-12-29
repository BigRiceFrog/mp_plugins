"""
订阅规则拦截提醒

订阅自动搜索已经找到匹配资源，但资源被 MoviePilot 的过滤规则或订阅筛选条件拦截、
没有自动下载时，通过选定的渠道发送提醒。同一条资源在去重周期内只提醒一次，避免
定时搜索反复打扰；详情页按订阅合并显示历史拦截记录，新增拦截原地更新详情。

实现说明：MoviePilot 的订阅搜索本身已在「订阅活动」中记录每条被拒绝的资源及其原因
（优先级过滤规则 / 订阅筛选条件 / 洗版升级范围）。这里只包装订阅活动的收尾方法，
在一轮订阅搜索结束时读取这份结果并汇总提醒，不重复执行过滤，也不改动搜索链路。
"""

import asyncio
import base64
import hashlib
import html
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
import urllib.error
import urllib.request
import uuid
from urllib.parse import parse_qs, urlsplit
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fastapi import Body
from app.schemas.types import MessageType, NotificationChannel
from apscheduler.triggers.cron import CronTrigger
from app.sdk.config import settings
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
# 历史记录按需重搜使用独立线程池，避免阻塞 MoviePilot 的事件循环与插件首屏
_BROWSE_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="srn-browse")
# 按 run 实例 id 及 resource_id 双键暂存本轮被优先级拦截的种子对象（兼容 __slots__ 类与不同 run 引用，零额外搜索）
_TORRENT_CACHE: Dict[int, Dict[str, Any]] = {}
_TORRENT_BY_KEY: Dict[str, Tuple[float, Any]] = {}
_TORRENT_CACHE_LOCK = threading.Lock()
_RES_LOGGED = False
# 入库对账定时任务默认 Cron：每 6 小时整点执行一次
DEFAULT_RECONCILE_CRON = "0 */6 * * *"

# 订阅活动记录中的拒绝原因
REASON_RULE = "不符合优先级过滤规则"
REASON_SCOPE = "不符合洗版范围或升级优先级"
REASON_FILTER_FALLBACK = "不符合筛选条件"

# 去重记录最多保留的条目数
_MAX_NOTIFIED = 2000
# 详情页合并后最多保留的订阅卡片数
_MAX_HISTORY = 300
# 单个订阅合并卡片最多保留的拦截资源条目数
_MAX_MERGED_ITEMS = 50
# 单个卡片默认展示的资源条数，超出折叠
_VISIBLE_ITEMS = 3
# 详情页默认展示的卡片数，超出点击「加载更多」
_PAGE_SIZE = 20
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
_SHORT_TO_REASON = {v: k for k, v in _REASON_SHORT.items()}

# 请求企微群机器人与下载封面图时使用的 UA
_UA = "Mozilla/5.0 (compatible; MoviePilot-SubscribeRuleNotifier/1.0)"

# 解析历史正文里的资源条目：`- 站点｜标题〔短原因〕` 或 `- 标题〔短原因〕`
_BULLET_RE = re.compile(r"^- (.+?)(?:〔([^〕]+)〕)?\s*$")
_QUOTE_REASON_RE = re.compile(r"^>\s*拦截原因[:：]\s*(.+?)\s*$")
_OMITTED_RE = re.compile(r"^另有\s*\d+\s*个资源未列出$")

# 详情页样式：全部使用 Vuetify 主题变量，深浅色模式自动适配
_PAGE_CSS = (
    ".srn-stat-card{border:1px solid rgba(var(--v-theme-on-surface),0.09);border-radius:12px;"
    "background:rgba(var(--v-theme-on-surface),0.03);padding:12px 14px;margin-bottom:12px}"
    ".srn-stat-grid{display:flex;flex-wrap:wrap;align-items:center;gap:12px 24px}"
    ".srn-kpi{min-width:64px}"
    ".srn-kpi-lbl{font-size:12px;color:rgba(var(--v-theme-on-surface),0.58);line-height:1.3}"
    ".srn-kpi-val{font-size:20px;font-weight:600;line-height:1.3;margin-top:2px;color:rgb(var(--v-theme-on-surface))}"
    ".srn-kpi-err{color:rgb(var(--v-theme-error))}"
    ".srn-kpi-ok{color:rgb(var(--v-theme-success))}"
    ".srn-kpi-time{font-size:14px;font-weight:500}"
    ".srn-meta-pills{margin-left:auto;display:flex;flex-wrap:wrap;gap:6px;align-items:center}"
    ".srn-pill{font-size:11px;line-height:1;padding:5px 8px;border-radius:999px;"
    "background:rgba(var(--v-theme-on-surface),0.07);color:rgba(var(--v-theme-on-surface),0.72);"
    "white-space:nowrap}"
    ".srn-pill-ok{background:rgba(var(--v-theme-success),0.14);color:rgb(var(--v-theme-success))}"
    ".srn-pill-warn{background:rgba(var(--v-theme-warning),0.16);color:rgb(var(--v-theme-warning))}"
    ".srn-filter-bar{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-bottom:10px}"
    ".srn-seg{display:inline-flex;align-items:center;gap:4px;padding:3px;border-radius:10px;"
    "background:rgba(var(--v-theme-on-surface),0.05);border:1px solid rgba(var(--v-theme-on-surface),0.08)}"
    ".srn-flt{height:28px;padding:0 10px;border:0;border-radius:7px;font-size:12px;font-weight:500;"
    "background:transparent;color:rgba(var(--v-theme-on-surface),0.68);cursor:pointer;font-family:inherit;"
    "transition:background-color .15s ease,color .15s ease}"
    ".srn-flt.active{background:rgb(var(--v-theme-primary));color:rgb(var(--v-theme-on-primary))}"
    ".srn-search{flex:1 1 200px;min-width:160px;max-width:320px;height:34px;padding:0 10px;"
    "border-radius:9px;border:1px solid rgba(var(--v-theme-on-surface),0.14);"
    "background:rgba(var(--v-theme-on-surface),0.03);color:rgb(var(--v-theme-on-surface));"
    "font-size:13px;font-family:inherit;outline:none;transition:border-color .15s ease}"
    ".srn-search:focus{border-color:rgba(var(--v-theme-primary),0.7)}"
    ".srn-search::placeholder{color:rgba(var(--v-theme-on-surface),0.42)}"
    ".srn-bar{display:flex;align-items:center;flex-wrap:wrap;gap:8px;padding:9px 12px;"
    "margin:0 0 10px;border-radius:12px;background:rgba(var(--v-theme-on-surface),0.04);"
    "border:1px solid rgba(var(--v-theme-on-surface),0.09)}"
    ".srn-all{display:inline-flex;align-items:center;gap:6px;cursor:pointer;font-size:13px;"
    "color:rgba(var(--v-theme-on-surface),0.78);user-select:none;padding:2px 4px}"
    ".srn-bar .srn-cb{width:18px;height:18px;margin:0;cursor:pointer;accent-color:rgb(var(--v-theme-primary))}"
    ".srn-count{font-size:12px;color:rgba(var(--v-theme-on-surface),0.6);min-width:52px}"
    ".srn-gap{flex:1 1 auto}"
    ".srn-btn{height:31px;padding:0 13px;border:0;border-radius:8px;font-size:12px;font-weight:600;"
    "cursor:pointer;display:inline-flex;align-items:center;justify-content:center;line-height:1;"
    "font-family:inherit;transition:opacity .15s ease,background-color .15s ease;white-space:nowrap}"
    ".srn-btn:disabled{cursor:not-allowed}"
    ".srn-btn-push{min-width:78px;background:rgba(var(--v-theme-primary),0.15);color:rgb(var(--v-theme-primary))}"
    ".srn-btn-del{min-width:108px;background:rgba(var(--v-theme-error),0.15);color:rgb(var(--v-theme-error))}"
    ".srn-btn-ghost{background:transparent;color:rgba(var(--v-theme-on-surface),0.68);"
    "border:1px solid rgba(var(--v-theme-on-surface),0.16)}"
    ".srn-btn-help{height:31px;padding:0 10px;border-radius:8px;border:1px solid rgba(var(--v-theme-on-surface),0.12);"
    "background:transparent;color:rgba(var(--v-theme-on-surface),0.62);font-size:12px;cursor:pointer;font-family:inherit}"
    ".srn-help{display:none;font-size:12px;line-height:1.6;color:rgba(var(--v-theme-on-surface),0.68);"
    "padding:9px 12px;margin:0 0 10px;border-radius:10px;background:rgba(var(--v-theme-on-surface),0.04);"
    "border:1px solid rgba(var(--v-theme-on-surface),0.08)}"
    ".srn-help.open{display:block}"
    ".srn-toast{display:none;align-items:center;gap:8px;font-size:12px;line-height:1.5;padding:8px 12px;"
    "margin:0 0 10px;border-radius:10px;background:rgba(var(--v-theme-success),0.12);"
    "color:rgb(var(--v-theme-success));border:1px solid rgba(var(--v-theme-success),0.26)}"
    ".srn-toast.show{display:flex}"
    ".srn-toast.bad{background:rgba(var(--v-theme-error),0.12);color:rgb(var(--v-theme-error));"
    "border-color:rgba(var(--v-theme-error),0.28)}"
    ".srn-toast-close{margin-left:auto;border:0;background:transparent;color:inherit;cursor:pointer;"
    "font-size:15px;line-height:1;padding:0 4px;opacity:0.7}"
    ".srn-row{margin-bottom:12px;border-radius:12px;padding:12px;"
    "border:1.5px solid rgba(var(--v-theme-on-surface),0.10);"
    "background:rgb(var(--v-theme-surface));"
    "transition:background-color .15s ease,border-color .15s ease,box-shadow .15s ease}"
    ".srn-row:hover{border-color:rgba(var(--v-theme-on-surface),0.22)}"
    ".srn-row.srn-on{background:rgba(var(--v-theme-primary),0.10);"
    "border-color:rgb(var(--v-theme-primary));"
    "box-shadow:0 0 0 2px rgba(var(--v-theme-primary),0.32),0 6px 18px rgba(var(--v-theme-primary),0.12)}"
    ".srn-card-layout{display:flex;align-items:flex-start;gap:12px}"
    ".srn-poster-wrap{position:relative;flex:0 0 auto;width:88px;height:132px;aspect-ratio:2/3;"
    "border-radius:8px;overflow:hidden;background:rgba(var(--v-theme-on-surface),0.06);"
    "cursor:pointer;user-select:none;-webkit-tap-highlight-color:transparent;"
    "transition:box-shadow .15s ease,transform .12s ease}"
    ".srn-poster-wrap:hover{box-shadow:0 0 0 2px rgba(var(--v-theme-primary),0.45)}"
    ".srn-poster-wrap:active{transform:scale(0.97)}"
    ".srn-poster-wrap:focus-visible{outline:2px solid rgb(var(--v-theme-primary));outline-offset:2px}"
    ".srn-row.srn-on .srn-poster-wrap{box-shadow:0 0 0 2px rgb(var(--v-theme-primary))}"
    ".srn-row.srn-on .srn-poster-wrap::after{content:'✓';position:absolute;top:6px;right:6px;"
    "width:22px;height:22px;border-radius:999px;background:rgb(var(--v-theme-primary));"
    "color:rgb(var(--v-theme-on-primary));font-size:13px;font-weight:700;line-height:22px;"
    "text-align:center;box-shadow:0 2px 6px rgba(0,0,0,0.32)}"
    ".srn-poster-img{width:100%;height:100%;object-fit:cover;display:block}"
    ".srn-poster-empty{width:100%;height:100%;display:flex;align-items:center;justify-content:center;"
    "font-size:11px;color:rgba(var(--v-theme-on-surface),0.45)}"
    ".srn-body{flex:1 1 auto;min-width:0}"
    ".srn-head{display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px}"
    ".srn-title{font-size:14px;font-weight:600;color:rgb(var(--v-theme-on-surface));overflow-wrap:anywhere}"
    ".srn-badge{font-size:11px;line-height:1;padding:3px 7px;border-radius:999px;font-weight:600;white-space:nowrap}"
    ".srn-badge-ok{background:rgba(var(--v-theme-success),0.16);color:rgb(var(--v-theme-success))}"
    ".srn-badge-err{background:rgba(var(--v-theme-error),0.16);color:rgb(var(--v-theme-error))}"
    ".srn-badge-info{background:rgba(var(--v-theme-primary),0.14);color:rgb(var(--v-theme-primary));font-weight:500}"
    ".srn-badge-new{background:rgba(var(--v-theme-warning),0.18);color:rgb(var(--v-theme-warning));font-weight:600}"
    ".srn-meta{font-size:12px;color:rgba(var(--v-theme-on-surface),0.56);white-space:nowrap}"
    ".srn-actions{margin-left:auto;display:inline-flex;align-items:center;gap:4px}"
    ".srn-act{height:26px;padding:0 8px;border-radius:6px;border:1px solid rgba(var(--v-theme-on-surface),0.14);"
    "background:transparent;color:rgba(var(--v-theme-on-surface),0.68);font-size:11px;cursor:pointer;"
    "font-family:inherit;white-space:nowrap;transition:background-color .15s ease,color .15s ease}"
    ".srn-act:hover{background:rgba(var(--v-theme-on-surface),0.07);color:rgb(var(--v-theme-on-surface))}"
    ".srn-act-del:hover{background:rgba(var(--v-theme-error),0.12);color:rgb(var(--v-theme-error));"
    "border-color:rgba(var(--v-theme-error),0.32)}"
    ".srn-err-box{margin-top:8px;padding:6px 10px;border-radius:8px;font-size:12px;line-height:1.45;"
    "background:rgba(var(--v-theme-error),0.10);color:rgb(var(--v-theme-error));"
    "border:1px solid rgba(var(--v-theme-error),0.24);overflow-wrap:anywhere}"
    ".srn-items{margin-top:8px;display:flex;flex-direction:column;gap:5px}"
    ".srn-item{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 7px;padding:5px 8px;"
    "border-radius:7px;background:rgba(var(--v-theme-on-surface),0.035);font-size:12.5px;line-height:1.45}"
    ".srn-item-extra{display:none}"
    ".srn-row.srn-expanded .srn-item-extra{display:flex}"
    ".srn-site{font-size:11px;font-weight:600;padding:1px 6px;border-radius:4px;white-space:nowrap;"
    "background:rgba(var(--v-theme-primary),0.11);color:rgb(var(--v-theme-primary))}"
    ".srn-item-title{flex:1 1 180px;min-width:0;color:rgba(var(--v-theme-on-surface),0.88);overflow-wrap:anywhere}"
    ".srn-item-link{color:rgb(var(--v-theme-primary));text-decoration:none;cursor:pointer}"
    ".srn-item-link:hover{text-decoration:underline}"
    ".srn-item-resolve{cursor:pointer;border-bottom:1px dashed rgba(var(--v-theme-primary),0.45)}"
    ".srn-reason{font-size:11px;padding:1px 6px;border-radius:4px;white-space:nowrap;"
    "background:rgba(var(--v-theme-on-surface),0.08);color:rgba(var(--v-theme-on-surface),0.66)}"
    ".srn-item-time{font-size:11px;color:rgba(var(--v-theme-on-surface),0.45);white-space:nowrap}"
    ".srn-item-right{flex:0 0 auto;margin-left:auto;display:flex;align-items:center;justify-content:flex-end}"
    ".srn-item-top{display:flex;flex-wrap:wrap;align-items:center;justify-content:flex-end;gap:4px 7px}"
    ".srn-dl{flex:0 0 auto;margin-left:auto;font-size:11px;line-height:1.2;padding:2px 8px;border-radius:5px;"
    "border:1px solid rgba(var(--v-theme-primary),0.35);background:rgba(var(--v-theme-primary),0.10);"
    "color:rgb(var(--v-theme-primary));cursor:pointer;font-family:inherit;font-weight:600}"
    ".srn-dl:hover{background:rgba(var(--v-theme-primary),0.20)}"
    ".srn-dl:disabled{opacity:0.55;cursor:default}"
    ".srn-item-detail{flex:1 0 100%;display:flex;flex-wrap:wrap;align-items:center;gap:4px 5px;font-size:11.5px;line-height:1.35;margin-top:4px;color:rgba(var(--v-theme-on-surface),0.56);padding-left:2px;overflow-wrap:anywhere}"
    ".srn-det-lbl{color:rgba(var(--v-theme-on-surface),0.58);white-space:nowrap}"
    ".srn-det-note{font-size:11px;color:rgba(var(--v-theme-on-surface),0.45);white-space:nowrap}"
    ".srn-chip{display:inline-flex;align-items:center;font-size:11px;line-height:1.25;padding:2px 7px;border-radius:999px;font-weight:500;background:rgba(var(--v-theme-error),0.13);color:rgb(var(--v-theme-error));border:1px solid rgba(var(--v-theme-error),0.28);overflow-wrap:anywhere}"
    ".srn-chip strong{font-weight:700}"
    ".srn-act-collapse{display:none;color:rgb(var(--v-theme-primary));border-color:rgba(var(--v-theme-primary),0.36)}"
    ".srn-act-collapse:hover{background:rgba(var(--v-theme-primary),0.12);color:rgb(var(--v-theme-primary))}"
    ".srn-row.srn-expanded .srn-act-collapse{display:inline-flex;align-items:center}"
    ".srn-more-items{margin-top:6px;padding:0;border:0;background:transparent;cursor:pointer;"
    "font-size:12px;color:rgb(var(--v-theme-primary));font-family:inherit}"
    ".srn-foot{margin-top:8px;font-size:11.5px;color:rgba(var(--v-theme-on-surface),0.50);line-height:1.45}"
    ".srn-load-more{display:none;width:100%;height:38px;margin-top:4px;border-radius:10px;"
    "border:1px solid rgba(var(--v-theme-on-surface),0.14);background:rgba(var(--v-theme-on-surface),0.03);"
    "color:rgba(var(--v-theme-on-surface),0.78);font-size:13px;font-weight:500;cursor:pointer;font-family:inherit}"
    ".srn-load-more.show{display:block}"
    ".srn-empty{text-align:center;padding:36px 16px;border-radius:12px;"
    "border:1px dashed rgba(var(--v-theme-on-surface),0.16);color:rgba(var(--v-theme-on-surface),0.58)}"
    ".srn-empty-title{font-size:14px;font-weight:600;margin-top:8px;color:rgba(var(--v-theme-on-surface),0.78)}"
    ".srn-empty-sub{font-size:12px;margin-top:4px;line-height:1.5}"
    ".srn-mask{position:fixed;inset:0;z-index:9999;display:none;align-items:center;justify-content:center;"
    "padding:16px;background:rgba(0,0,0,0.62)}"
    ".srn-mask.show{display:flex}"
    ".srn-dlg{width:100%;max-width:560px;max-height:90vh;overflow:auto;border-radius:16px;"
    "background:rgb(var(--v-theme-surface));color:rgb(var(--v-theme-on-surface));"
    "border:1px solid rgba(var(--v-theme-on-surface),0.12);box-shadow:0 20px 60px rgba(0,0,0,0.45)}"
    ".srn-dlg-head{display:flex;align-items:flex-start;gap:10px;padding:14px 18px;"
    "border-bottom:1px solid rgba(var(--v-theme-on-surface),0.10)}"
    ".srn-dlg-title{font-size:16px;font-weight:600;line-height:1.3}"
    ".srn-dlg-sub{font-size:12.5px;opacity:0.66;margin-top:3px;overflow-wrap:anywhere}"
    ".srn-dlg-x{margin-left:auto;border:0;background:transparent;color:inherit;cursor:pointer;"
    "font-size:20px;line-height:1;padding:2px 6px;opacity:0.7}"
    ".srn-dlg-x:hover{opacity:1}"
    ".srn-dlg-body{padding:10px 18px 4px}"
    ".srn-dlg-row{display:flex;align-items:flex-start;gap:12px;padding:10px 0}"
    ".srn-dlg-row+.srn-dlg-row{border-top:1px solid rgba(var(--v-theme-on-surface),0.07)}"
    ".srn-dlg-ico{flex:0 0 20px;text-align:center;opacity:0.72;font-size:15px}"
    ".srn-dlg-main{flex:1;min-width:0}"
    ".srn-dlg-name{font-size:14px;font-weight:600;line-height:1.45;overflow-wrap:anywhere}"
    ".srn-dlg-seed{font-size:12px;font-weight:600;color:#2e9e5b;margin-left:6px;white-space:nowrap}"
    ".srn-dlg-peer{font-size:12px;font-weight:600;color:#d97706;margin-left:4px;white-space:nowrap}"
    ".srn-dlg-desc{font-size:12.5px;line-height:1.5;opacity:0.72;overflow-wrap:anywhere}"
    ".srn-dlg-size{display:inline-block;font-size:12.5px;font-weight:600;padding:3px 9px;border-radius:6px;"
    "background:rgba(var(--v-theme-on-surface),0.08)}"
    ".srn-dlg-fields{display:flex;gap:12px;padding:4px 18px 0}"
    ".srn-dlg-field{display:flex;flex-direction:column;align-items:stretch;gap:4px;padding:8px 18px}"
    ".srn-dlg-fields .srn-dlg-field{flex:1 1 0;min-width:0;padding:8px 0}"
    ".srn-dlg-lbl{font-size:12.5px;color:rgb(var(--v-theme-primary));white-space:nowrap}"
    ".srn-dlg-sel{width:100%;min-width:0;height:34px;padding:0 8px;border-radius:6px;font-family:inherit;font-size:12.5px;"
    "background:rgba(var(--v-theme-on-surface),0.06);color:rgb(var(--v-theme-on-surface));"
    "border:1px solid rgba(var(--v-theme-on-surface),0.16)}"
    ".srn-dlg-path-input::placeholder{color:rgba(var(--v-theme-on-surface),0.45)}"
    ".srn-dlg-adv-toggle{border:0;background:transparent;padding:6px 18px;font-family:inherit;font-size:12px;"
    "color:rgb(var(--v-theme-primary));cursor:pointer}"
    ".srn-dlg-adv{display:none;padding:0 18px 6px}"
    ".srn-dlg-adv.show{display:block}"
    ".srn-dlg-foot{display:flex;justify-content:center;gap:10px;padding:8px 18px 18px}"
    ".srn-dlg-ok{min-width:146px;height:38px;border:0;border-radius:19px;font-family:inherit;font-size:13px;"
    "font-weight:600;background:rgb(var(--v-theme-primary));color:rgb(var(--v-theme-on-primary));cursor:pointer}"
    ".srn-dlg-ok:disabled{opacity:0.55;cursor:default}"
    ".srn-dlg-cancel{min-width:90px;height:38px;border-radius:19px;font-family:inherit;font-size:13px;"
    "background:rgba(var(--v-theme-on-surface),0.06);color:rgb(var(--v-theme-on-surface));"
    "border:1px solid rgba(var(--v-theme-on-surface),0.16);cursor:pointer}"
    "@media (max-width:600px){"
    ".srn-dlg-fields{flex-direction:column;gap:0}"
    ".srn-stat-card{padding:10px 12px}"
    ".srn-stat-grid{gap:10px 16px}"
    ".srn-kpi{min-width:calc(50% - 12px)}"
    ".srn-kpi-val{font-size:18px}"
    ".srn-meta-pills{margin-left:0;width:100%}"
    ".srn-filter-bar{gap:6px}"
    ".srn-seg{width:100%}"
    ".srn-flt{flex:1 1 0;height:32px;padding:0 6px}"
    ".srn-search{flex:1 1 160px;min-width:0;max-width:none;height:36px}"
    ".srn-btn-help{height:36px;padding:0 12px}"
    ".srn-bar{padding:8px 10px;gap:7px}"
    ".srn-gap{display:none}"
    ".srn-btn{flex:1 1 calc(33.33% - 6px);min-width:0;height:34px;padding:0 8px;font-size:12px}"
    ".srn-row{padding:10px;margin-bottom:10px}"
    ".srn-card-layout{gap:10px}"
    ".srn-poster-wrap{width:64px;height:96px}"
    ".srn-row.srn-on .srn-poster-wrap::after{top:4px;right:4px;width:20px;height:20px;font-size:12px;line-height:20px}"
    ".srn-head{gap:5px 6px}"
    ".srn-title{font-size:13.5px}"
    ".srn-meta{font-size:11.5px}"
    ".srn-actions{margin-left:0;width:100%;margin-top:4px;justify-content:flex-end}"
    ".srn-act{height:28px;padding:0 10px;font-size:11.5px}"
    ".srn-item{font-size:12px;padding:6px 8px;gap:4px 6px}"
    ".srn-item-right{order:2;margin-left:auto}"
    ".srn-item-title{flex:1 1 100%;order:1}"
    ".srn-item-detail{order:3;font-size:11px;gap:4px;padding-left:0}"
    ".srn-chip{font-size:10.5px;padding:2px 6px}"
    ".srn-more-items{padding:6px 0;font-size:12.5px}"
    "}"
)

# 详情页前端交互脚本：支持可重入 init()，修复 SPA 路由切回后的状态残留
_PAGE_JS = (
    "(function () {"
    "var state = { sel: {}, status: 'all', kw: '', limit: " + str(_PAGE_SIZE) + ", timer: null };"
    "function q(id) { return document.getElementById(id); }"
    "function rows() { return document.querySelectorAll('.srn-row[data-id]'); }"
    "function ids() { var out = [], k; for (k in state.sel) { if (state.sel[k]) { out.push(k); } } return out; }"
    "function label(btn, text) {"
    "var t = btn ? btn.querySelector('.srn-txt') : null;"
    "if (t) { t.textContent = text; }"
    "}"
    "function toast(text, bad) {"
    "var box = q('srn-toast'), msg = q('srn-toast-msg');"
    "if (!box || !msg) { return; }"
    "msg.textContent = text;"
    "box.className = bad ? 'srn-toast show bad' : 'srn-toast show';"
    "if (state.timer) { clearTimeout(state.timer); }"
    "if (!bad) { state.timer = setTimeout(function () { box.className = 'srn-toast'; }, 5000); }"
    "}"
    "function hideToast() {"
    "var box = q('srn-toast');"
    "if (box) { box.className = 'srn-toast'; }"
    "}"
    "function toggleHelp() {"
    "var h = q('srn-help');"
    "if (h) { h.classList.toggle('open'); }"
    "}"
    "function pad(n) { return (n < 10 ? '0' : '') + n; }"
    "function fmt(ts) {"
    "var d = new Date(ts * 1000);"
    "return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())"
    "+ ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());"
    "}"
    "function visibleRows() {"
    "var list = rows(), out = [], i, st, hay;"
    "for (i = 0; i < list.length; i++) {"
    "st = list[i].getAttribute('data-status') || '';"
    "hay = (list[i].getAttribute('data-search') || '').toLowerCase();"
    "if (state.status !== 'all' && st !== state.status) { continue; }"
    "if (state.kw && hay.indexOf(state.kw) === -1) { continue; }"
    "out.push(list[i]);"
    "}"
    "return out;"
    "}"
    "function applyView() {"
    "var list = rows(), match = visibleRows(), i, card, set = {}, shown = 0;"
    "for (i = 0; i < match.length; i++) { set[match[i].getAttribute('data-id')] = 1; }"
    "for (i = 0; i < list.length; i++) {"
    "card = list[i];"
    "if (set[card.getAttribute('data-id')] && shown < state.limit) {"
    "card.style.display = ''; shown++;"
    "} else {"
    "card.style.display = 'none';"
    "}"
    "}"
    "var more = q('srn-load-more');"
    "if (more) {"
    "var rest = match.length - shown;"
    "more.className = rest > 0 ? 'srn-load-more show' : 'srn-load-more';"
    "if (rest > 0) { more.textContent = '加载更多（剩余 ' + rest + ' 个订阅）'; }"
    "}"
    "var emp = q('srn-empty'), empT = q('srn-empty-title'), empS = q('srn-empty-sub');"
    "if (emp) {"
    "if (list.length === 0) {"
    "emp.style.display = 'block';"
    "if (empT) { empT.textContent = emp.getAttribute('data-orig-title') || '暂无拦截记录'; }"
    "if (empS) { empS.textContent = emp.getAttribute('data-orig-sub') || ''; }"
    "} else if (match.length === 0) {"
    "emp.style.display = 'block';"
    "if (empT) { empT.textContent = '没有符合筛选条件的记录'; }"
    "if (empS) { empS.textContent = '试试切换状态标签或清空搜索关键词。'; }"
    "} else {"
    "emp.style.display = 'none';"
    "}"
    "}"
    "sync(); syncPosters();"
    "}"
    "function restat() {"
    "var list = rows(), total = list.length, ok = 0, fail = 0, items = 0, latest = 0, i, ts, e;"
    "for (i = 0; i < total; i++) {"
    "if (list[i].getAttribute('data-status') === 'success') { ok++; } else { fail++; }"
    "items += parseInt(list[i].getAttribute('data-count'), 10) || 0;"
    "ts = parseFloat(list[i].getAttribute('data-time')) || 0;"
    "if (ts > latest) { latest = ts; }"
    "}"
    "e = q('srn-stat-total'); if (e) { e.textContent = String(total); }"
    "e = q('srn-stat-items'); if (e) { e.textContent = String(items); }"
    "e = q('srn-stat-fail'); if (e) { e.textContent = String(fail); e.className = fail ? 'srn-kpi-val srn-kpi-err' : 'srn-kpi-val'; }"
    "e = q('srn-stat-latest'); if (e) { e.textContent = total ? fmt(latest) : '暂无'; }"
    "e = q('srn-flt-all'); if (e) { e.textContent = '全部 (' + total + ')'; }"
    "e = q('srn-flt-ok'); if (e) { e.textContent = '成功 (' + ok + ')'; }"
    "e = q('srn-flt-fail'); if (e) { e.textContent = '失败 (' + fail + ')'; }"
    "var bar = q('srn-bar'); if (bar) { bar.style.display = total ? '' : 'none'; }"
    "var fbar = q('srn-filter-bar'); if (fbar) { fbar.style.display = total ? '' : 'none'; }"
    "}"
    "function sync() {"
    "var n = ids().length;"
    "var cnt = q('srn-count');"
    "if (cnt) { cnt.textContent = n ? '已选 ' + n + ' 项' : '未选择'; }"
    "var btn = q('srn-delete');"
    "if (btn) {"
    "btn.disabled = n === 0; btn.style.opacity = n ? '1' : '0.45';"
    "if (btn.getAttribute('data-armed') !== '1') { label(btn, n ? '删除选中 (' + n + ')' : '删除选中'); }"
    "}"
    "var push = q('srn-push');"
    "if (push && push.getAttribute('data-busy') !== '1') { push.disabled = n === 0; push.style.opacity = n ? '1' : '0.45'; }"
    "var all = q('srn-all');"
    "if (all) {"
    "var vis = visibleRows(), picked = 0, i, id;"
    "for (i = 0; i < vis.length; i++) { id = vis[i].getAttribute('data-id'); if (state.sel[id]) { picked++; } }"
    "all.checked = vis.length > 0 && picked === vis.length;"
    "all.disabled = vis.length === 0;"
    "}"
    "}"
    "function toggle(el, id) {"
    "var on = !state.sel[id];"
    "if (on) { state.sel[id] = 1; } else { delete state.sel[id]; }"
    "var row = el && el.closest ? el.closest('.srn-row') : null;"
    "if (row) { row.classList.toggle('srn-on', on); }"
    "var pw = row ? row.querySelector('.srn-poster-wrap') : el;"
    "if (pw) { pw.setAttribute('aria-pressed', on ? 'true' : 'false'); }"
    "sync();"
    "}"
    "function all(el) {"
    "var vis = visibleRows(), i, id, pw;"
    "for (i = 0; i < vis.length; i++) {"
    "id = vis[i].getAttribute('data-id');"
    "vis[i].classList.toggle('srn-on', !!el.checked);"
    "pw = vis[i].querySelector('.srn-poster-wrap');"
    "if (pw) { pw.setAttribute('aria-pressed', el.checked ? 'true' : 'false'); }"
    "if (el.checked) { state.sel[id] = 1; } else { delete state.sel[id]; }"
    "}"
    "sync();"
    "}"
    "function setFilter(st, btn) {"
    "state.status = st; state.limit = " + str(_PAGE_SIZE) + ";"
    "var bs = document.querySelectorAll('.srn-flt'), i;"
    "for (i = 0; i < bs.length; i++) { bs[i].classList.remove('active'); }"
    "if (btn) { btn.classList.add('active'); }"
    "applyView();"
    "}"
    "function onSearch(el) {"
    "state.kw = (el.value || '').trim().toLowerCase();"
    "state.limit = " + str(_PAGE_SIZE) + ";"
    "applyView();"
    "}"
    "function loadMore() { state.limit += " + str(_PAGE_SIZE) + "; applyView(); }"
    "function syncPosters() {"
    "var list = rows(), wide = window.innerWidth > 600, i, row, body, pw, bh, h;"
    "for (i = 0; i < list.length; i++) {"
    "row = list[i]; if (row.style.display === 'none') { continue; }"
    "pw = row.querySelector('.srn-poster-wrap'); body = row.querySelector('.srn-body');"
    "if (!pw || !body) { continue; }"
    "if (!wide) { pw.style.height = ''; pw.style.width = ''; continue; }"
    "bh = body.getBoundingClientRect().height;"
    "if (bh <= 0) { continue; }"
    "h = Math.min(Math.max(Math.round(bh), 108), 220);"
    "pw.style.height = h + 'px'; pw.style.width = Math.round(h * 2 / 3) + 'px';"
    "}"
    "}"
    "function toggleItems(btn) {"
    "var row = btn && btn.closest ? btn.closest('.srn-row') : null;"
    "if (!row) { return; }"
    "var on = row.classList.toggle('srn-expanded');"
    "var mb = row.querySelector('.srn-more-items');"
    "if (mb) { mb.textContent = on ? '收起资源列表' : (mb.getAttribute('data-more-label') || '展开全部'); }"
    "syncPosters();"
    "}"
    "function apiGet(path, done) {"
    "var api = window.MoviePilotAPI;"
    "if (!api || typeof api.get !== 'function') { done(false, { message: '接口未就绪' }); return; }"
    "api.get(path).then(function (r) {"
    "if (r && r.success === false) { done(false, r); return; }"
    "var data = (r && typeof r === 'object' && !Array.isArray(r) && Object.prototype.hasOwnProperty.call(r, 'data')) ? r.data : r;"
    "done(true, data);"
    "}).catch(function (e) {"
    "console.error(e); done(false, { message: '请求失败' });"
    "});"
    "}"
    "function apiPost(path, body, done) {"
    "var api = window.MoviePilotAPI;"
    "if (!api || typeof api.post !== 'function') { done(false, { message: '接口未就绪' }); return; }"
    "api.post(path, body).then(function (r) {"
    "if (r && r.success === false) { done(false, r); return; }"
    "done(true, r || {});"
    "}).catch(function (e) {"
    "console.error(e);"
    "var d = e && e.response && e.response.data ? e.response.data : null;"
    "done(false, d || { message: '请求失败' });"
    "});"
    "}"
    "function post(path, body, done) {"
    "apiPost('plugin/SubscribeRuleNotifier/' + path, body, done);"
    "}"
    "function drop(list) {"
    "var cards = rows(), i, k, id;"
    "for (i = 0; i < cards.length; i++) {"
    "id = cards[i].getAttribute('data-id');"
    "for (k = 0; k < list.length; k++) {"
    "if (id === list[k]) {"
    "if (cards[i].parentNode) { cards[i].parentNode.removeChild(cards[i]); }"
    "delete state.sel[id]; break;"
    "}"
    "}"
    "}"
    "restat(); applyView();"
    "}"
    "function del(btn) {"
    "var list = ids(); if (!list.length) { return; }"
    "if (btn.getAttribute('data-armed') !== '1') {"
    "btn.setAttribute('data-armed', '1'); label(btn, '确认删除 ' + list.length + ' 项？');"
    "if (window.__srnDelTimer) { clearTimeout(window.__srnDelTimer); }"
    "window.__srnDelTimer = setTimeout(function () { btn.setAttribute('data-armed', '0'); sync(); }, 5000);"
    "return;"
    "}"
    "if (window.__srnDelTimer) { clearTimeout(window.__srnDelTimer); window.__srnDelTimer = null; }"
    "btn.setAttribute('data-armed', '0'); btn.disabled = true; btn.style.opacity = '0.6'; label(btn, '删除中…');"
    "post('clear', { ids: list }, function (ok, r) {"
    "btn.disabled = false; btn.style.opacity = '1'; label(btn, '删除选中');"
    "if (!ok) { sync(); toast('删除失败：' + ((r && r.message) || '未知错误'), true); return; }"
    "drop(list);"
    "toast('已删除 ' + (r.removed || list.length) + ' 个订阅卡片'"
    "+ (r.dedupe_cleared ? '，同步清除 ' + r.dedupe_cleared + ' 条去重缓存' : '') + '，之后可再次提醒');"
    "});"
    "}"
    "function delOne(btn, id) {"
    "if (!id) { return; }"
    "if (btn.getAttribute('data-armed') !== '1') {"
    "btn.setAttribute('data-armed', '1'); btn.textContent = '确认?';"
    "setTimeout(function () { if (btn && btn.parentNode) { btn.setAttribute('data-armed', '0'); btn.textContent = '删除'; } }, 4000);"
    "return;"
    "}"
    "btn.disabled = true; btn.textContent = '删除中';"
    "post('clear', { ids: [id] }, function (ok, r) {"
    "if (!ok) { btn.disabled = false; btn.setAttribute('data-armed', '0'); btn.textContent = '删除';"
    "toast('删除失败：' + ((r && r.message) || '未知错误'), true); return; }"
    "drop([id]);"
    "toast('已删除该订阅卡片'"
    "+ (r.dedupe_cleared ? '，同步清除 ' + r.dedupe_cleared + ' 条去重缓存' : '') + '，之后可再次提醒');"
    "});"
    "}"
    "function pushOne(btn, id) {"
    "if (!id) { return; }"
    "btn.disabled = true; btn.textContent = '推送中';"
    "post('push', { ids: [id] }, function (ok, r) {"
    "btn.disabled = false; btn.textContent = '重推';"
    "if (!ok) { toast('推送失败：' + ((r && r.message) || '未知错误'), true); return; }"
    "toast((r && r.message) || '已重新推送该订阅通知');"
    "});"
    "}"
    "function fmtSize(n) {"
    "var u = ['B', 'KB', 'MB', 'GB', 'TB'], i = 0, v = Number(n) || 0;"
    "while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }"
    "return v.toFixed(i === 0 ? 0 : 2) + ' ' + u[i];"
    "}"
    "function escHtml(s) {"
    "return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')"
    ".replace(/>/g, '&gt;').replace(/\"/g, '&quot;');"
    "}"
    "function openDetail(btn, rid, idx) {"
    "if (!rid) { return; }"
    "var w = null; try { w = window.open('', '_blank'); } catch (e) {}"
    "post('resolve', { record_id: rid, index: idx }, function (ok, r) {"
    "var u = ok && r && r.page_url;"
    "if (!u) { if (w) { try { w.close(); } catch (e) {} }"
    "toast('未能获取该种子的详情页地址，请重新触发一次订阅搜索', true); return; }"
    "if (btn && btn.tagName === 'A') { btn.href = u; btn.setAttribute('target', '_blank'); }"
    "if (w) { w.location.href = u; } else { window.location.href = u; }"
    "});"
    "}"
    "function dlOptions(list, kind) {"
    "var arr = Array.isArray(list) ? list : (list && Array.isArray(list.data) ? list.data : []), out = [], seen = {}, i, it, val, txt, alias;"
    "for (i = 0; i < arr.length; i++) {"
    "it = arr[i];"
    "if (kind === 'downloader') {"
    "val = typeof it === 'string' ? it : (it.name || '');"
    "txt = val;"
    "} else {"
    "val = typeof it === 'string' ? it : (it.save_path || it.download_path || it.name || '');"
    "alias = (it && typeof it === 'object') ? (it.name || '') : '';"
    "txt = (alias && alias !== val) ? (alias + ' (' + val + ')') : val;"
    "}"
    "if (!val || seen[val]) { continue; }"
    "seen[val] = 1; out.push({ value: val, text: txt });"
    "}"
    "return out;"
    "}"
    "function fillSelect(sel, list, placeholder, kind) {"
    "if (!sel) { return; }"
    "var opts = dlOptions(list, kind), out = '<option value=\"\">' + escHtml(placeholder) + '</option>', i;"
    "for (i = 0; i < opts.length; i++) {"
    "out += '<option value=\"' + escHtml(opts[i].value) + '\">' + escHtml(opts[i].text) + '</option>';"
    "}"
    "sel.innerHTML = out;"
    "}"
    "function fillPathList(el, list) {"
    "if (!el) { return; }"
    "var opts = dlOptions(list, 'path'), out = '', i;"
    "for (i = 0; i < opts.length; i++) {"
    "out += '<option value=\"' + escHtml(opts[i].value) + '\" label=\"' + escHtml(opts[i].text) + '\"></option>';"
    "}"
    "el.innerHTML = out;"
    "}"
    "function closeDlDialog() {"
    "var m = q('srn-dl-mask'); if (m) { m.className = 'srn-mask'; }"
    "state.dlTorrent = null;"
    "}"
    "function toggleAdv(el) {"
    "var box = q('srn-dlg-adv'); if (!box) { return; }"
    "var on = box.classList.toggle('show');"
    "if (el) { el.textContent = on ? '隐藏高级选项' : '显示高级选项'; }"
    "}"
    "function openDlDialog(data) {"
    "var t = data && data.torrent; if (!t) { toast('种子信息未就绪', true); return; }"
    "state.dlTorrent = t;"
    "var sub = q('srn-dlg-sub'), name = q('srn-dlg-name'), seed = q('srn-dlg-seed');"
    "var peer = q('srn-dlg-peer'), desc = q('srn-dlg-desc'), size = q('srn-dlg-size');"
    "if (sub) { sub.textContent = [t.site_name || data.site || '', t.title || ''].filter(Boolean).join(' - '); }"
    "if (name) { name.textContent = t.title || ''; }"
    "if (seed) { seed.textContent = t.seeders != null ? '↑' + t.seeders : ''; }"
    "if (peer) { peer.textContent = t.peers != null ? '↓' + t.peers : ''; }"
    "if (desc) { desc.textContent = t.description || ''; if (desc.parentNode) { desc.parentNode.style.display = t.description ? '' : 'none'; } }"
    "if (size) { size.textContent = fmtSize(t.size); }"
    "var m = q('srn-dl-mask'); if (m) { m.className = 'srn-mask show'; }"
    "apiGet('download/clients', function (ok, list) {"
    "fillSelect(q('srn-dlg-downloader'), ok ? list : [], '留空默认', 'downloader');"
    "});"
    "apiGet('download/paths', function (ok, list) {"
    "fillPathList(q('srn-dlg-path-list'), ok ? list : []);"
    "});"
    "}"
    "function dlSubmit() {"
    "var t = state.dlTorrent; if (!t) { toast('种子信息未就绪，请重新点下载', true); return; }"
    "var btn = q('srn-dlg-ok'); if (btn) { btn.disabled = true; btn.textContent = '提交中…'; }"
    "var payload = {"
    "torrent_in: t,"
    "downloader: (q('srn-dlg-downloader') || {}).value || null,"
    "save_path: ((q('srn-dlg-path') || {}).value || '').trim() || null"
    "};"
    "function send(allow) {"
    "if (allow) { payload.allow_unrecognized = true; } else { delete payload.allow_unrecognized; }"
    "apiPost('download/add', payload, function (ok, r) {"
    "if (!ok && r && r.data && r.data.requires_confirmation === true) {"
    "if (window.confirm('该资源无法识别媒体信息，是否仍要继续下载？')) { send(true); return; }"
    "if (btn) { btn.disabled = false; btn.textContent = '开始下载'; } return;"
    "}"
    "if (btn) { btn.disabled = false; btn.textContent = '开始下载'; }"
    "if (!ok) { toast('下载失败：' + ((r && r.message) || '未知错误'), true); return; }"
    "closeDlDialog(); toast('已提交下载');"
    "});"
    "}"
    "send(false);"
    "}"
    "function hostSdkList() {"
    "var out = [];"
    "try {"
    "var root = document.getElementById('app') || document.querySelector('[data-v-app]');"
    "var app = root && root.__vue_app__;"
    "if (!app) { return out; }"
    "var start = (app._container && app._container._vnode) || (root && root._vnode);"
    "if (!start) { return out; }"
    "var stack = [start], seen = (typeof WeakSet === 'function') ? new WeakSet() : null, n = 0, blind = 0, node, inst, prov, i;"
    "while (stack.length && n < 20000) {"
    "node = stack.pop(); n++;"
    "if (!node || typeof node !== 'object') { continue; }"
    "if (seen) { if (seen.has(node)) { continue; } seen.add(node); } else if (++blind > 20000) { break; }"
    "if (node.component && typeof node.component === 'object') {"
    "inst = node.component;"
    "try { prov = inst.provides; if (prov && prov['moviepilot:sdk']) { out.push(prov['moviepilot:sdk']); } } catch (e) {}"
    "if (inst.subTree) { stack.push(inst.subTree); }"
    "}"
    "if (node.children && typeof node.children !== 'string') {"
    "if (typeof node.children.length === 'number') {"
    "for (i = 0; i < node.children.length; i++) { if (node.children[i]) { stack.push(node.children[i]); } }"
    "} else { stack.push(node.children); }"
    "}"
    "if (node.dynamicChildren && node.dynamicChildren.length) {"
    "for (i = 0; i < node.dynamicChildren.length; i++) { if (node.dynamicChildren[i]) { stack.push(node.dynamicChildren[i]); } }"
    "}"
    "if (node.suspense) {"
    "if (node.suspense.activeBranch) { stack.push(node.suspense.activeBranch); }"
    "if (node.suspense.pendingBranch) { stack.push(node.suspense.pendingBranch); }"
    "}"
    "if (node.ssContent) { stack.push(node.ssContent); }"
    "if (node.ssFallback) { stack.push(node.ssFallback); }"
    "}"
    "} catch (e) {}"
    "return out;"
    "}"
    "function findHostSdk() {"
    "var list = hostSdkList(), i, sdk, ctx;"
    "for (i = 0; i < list.length; i++) {"
    "sdk = list[i];"
    "if (!sdk || !sdk.resources || typeof sdk.resources.download !== 'function') { continue; }"
    "if (typeof sdk.supports === 'function' && !sdk.supports('resources.download')) { continue; }"
    "try { ctx = sdk.context || {}; } catch (e) { ctx = {}; }"
    "if (ctx.pluginId === 'SubscribeRuleNotifier' || ctx.sourcePluginId === 'SubscribeRuleNotifier') { return sdk; }"
    "}"
    "return null;"
    "}"
    "function openNativeDownload(t) {"
    "var sdk = findHostSdk();"
    "if (!sdk) { return false; }"
    "var res;"
    "try { res = sdk.resources.download({ title: t.title || '', torrent: t }); } catch (e) { return false; }"
    "if (res && typeof res.then === 'function') {"
    "res.then(function (r) {"
    "if (!r || r.success === false) { openDlDialog({ torrent: t, site: t.site_name || '' }); }"
    "}).catch(function () { openDlDialog({ torrent: t, site: t.site_name || '' }); });"
    "return true;"
    "}"
    "return !!(res && res.success === true);"
    "}"
    "function download(btn, rid, idx) {"
    "if (!rid) { return; }"
    "btn.disabled = true; btn.textContent = '获取中';"
    "post('download_info', { record_id: rid, index: idx }, function (ok, r) {"
    "btn.disabled = false; btn.textContent = '下载';"
    "if (!ok) { toast('无法打开下载确认：' + ((r && r.message) || '未知错误'), true); return; }"
    "if (r && r.torrent && openNativeDownload(r.torrent)) { return; }"
    "openDlDialog(r);"
    "});"
    "}"
    "function clearAll(btn) {"
    "if (btn.getAttribute('data-armed') !== '1') {"
    "btn.setAttribute('data-armed', '1'); btn.textContent = '确认全部清除？';"
    "if (window.__srnClearTimer) { clearTimeout(window.__srnClearTimer); }"
    "window.__srnClearTimer = setTimeout(function () { btn.setAttribute('data-armed', '0'); btn.textContent = '全部清除'; }, 4000);"
    "return;"
    "}"
    "if (window.__srnClearTimer) { clearTimeout(window.__srnClearTimer); window.__srnClearTimer = null; }"
    "btn.setAttribute('data-armed', '0'); btn.disabled = true; btn.textContent = '清除中…';"
    "post('clear', { ids: [] }, function (ok, r) {"
    "btn.disabled = false; btn.textContent = '全部清除';"
    "if (!ok) { toast('清除失败：' + ((r && r.message) || '未知错误'), true); return; }"
    "var cards = rows(), i;"
    "for (i = 0; i < cards.length; i++) { if (cards[i].parentNode) { cards[i].parentNode.removeChild(cards[i]); } }"
    "state.sel = {}; restat(); applyView();"
    "toast('已清空全部通知记录与去重缓存');"
    "});"
    "}"
    "function push(btn) {"
    "var list = ids(); if (!list.length) { return; }"
    "btn.setAttribute('data-busy', '1'); btn.disabled = true; btn.style.opacity = '0.6'; label(btn, '推送中…');"
    "post('push', { ids: list }, function (ok, r) {"
    "btn.setAttribute('data-busy', '0'); btn.style.opacity = '1'; label(btn, '推送选中'); sync();"
    "if (!ok) { toast('推送失败：' + ((r && r.message) || '未知错误'), true); return; }"
    "toast((r && r.message) || ('已推送 ' + list.length + ' 项'));"
    "});"
    "}"
    "function init() {"
    "state.sel = {}; state.status = 'all'; state.kw = ''; state.limit = " + str(_PAGE_SIZE) + ";"
    "var s = q('srn-search'); if (s) { s.value = ''; }"
    "var bs = document.querySelectorAll('.srn-flt'), i;"
    "for (i = 0; i < bs.length; i++) { bs[i].classList.toggle('active', bs[i].id === 'srn-flt-all'); }"
    "var allCb = q('srn-all'); if (allCb) { allCb.checked = false; }"
    "var rs = rows(); for (i = 0; i < rs.length; i++) { rs[i].classList.remove('srn-on'); var pw = rs[i].querySelector('.srn-poster-wrap'); if (pw) { pw.setAttribute('aria-pressed', 'false'); } }"
    "restat(); applyView();"
    "}"
    "if (!window.__srnResizeBound) { window.__srnResizeBound = 1;"
    "window.addEventListener('resize', function () {"
    "if (window.__srnResizeTimer) { clearTimeout(window.__srnResizeTimer); }"
    "window.__srnResizeTimer = setTimeout(syncPosters, 120); }); }"
    "init();"
    "return { init: init, toggle: toggle, all: all, setFilter: setFilter, onSearch: onSearch,"
    "loadMore: loadMore, toggleItems: toggleItems, del: del, delOne: delOne, pushOne: pushOne,"
    "download: download, openDetail: openDetail, closeDlDialog: closeDlDialog, toggleAdv: toggleAdv,"
    "dlSubmit: dlSubmit, clearAll: clearAll, push: push, toggleHelp: toggleHelp, hideToast: hideToast, sync: sync };"
    "})()"
)


def _escape_attr(script: str) -> str:
    """把脚本转义成可放进 HTML 属性的形式，浏览器解析属性时会再还原。"""
    return script.replace("&", "&amp;").replace('"', "&quot;")


def _esc(value: Any) -> str:
    """安全转义插入 HTML 的文本。"""
    return html.escape(str(value or ""), quote=True)


def _fmt_short_time(ts: float) -> str:
    """格式化简短时间戳。"""
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%m-%d %H:%M")
    except Exception:
        return ""


def _fmt_full_time(ts: float) -> str:
    """格式化完整时间戳。"""
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ""


def _reason_short_label(reason: str) -> str:
    """返回拦截原因的短标签。"""
    if reason in _REASON_SHORT:
        return _REASON_SHORT[reason]
    if reason in _SHORT_TO_REASON:
        return reason
    if "洗版" in reason or "升级" in reason:
        return "洗版"
    if "优先级" in reason:
        return "优先级"
    if "筛选" in reason:
        return "筛选"
    return reason[:8] if reason else "拦截"


def _split_top_level(text: str, sep: str) -> List[str]:
    """按顶层分隔符切分（忽略中文/英文括号内部）。"""
    parts: List[str] = []
    buf: List[str] = []
    depth = 0
    for ch in text:
        if ch in ("（", "("):
            depth += 1
        elif ch in ("）", ")") and depth > 0:
            depth -= 1
        if ch == sep and depth == 0:
            seg = "".join(buf).strip()
            if seg:
                parts.append(seg)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _detail_chip_html(token: str) -> str:
    """将单个缺失条件统一渲染为红色警示胶囊，括号内差值加粗突出。"""
    tok = token.strip()
    if not tok:
        return ""
    m = re.match(r"^([^（]+?)（(.+)）$", tok)
    if m:
        body = f"{_esc(m.group(1).strip())}<strong>（{_esc(m.group(2).strip())}）</strong>"
    else:
        body = _esc(tok)
    return f'<span class="srn-chip">{body}</span>'


_DETAIL_SEG_RE = re.compile(
    r"^(规则组「[^」]+」(?:第\d+档)?缺：)(.+?)(?:（共(\d+)档均未过）)?$"
)


def _render_detail_html(detail: str, tail: str = "") -> str:
    """把拦截详情字符串渲染为「弱化前缀 + 彩色缺失项胶囊 + 弱化说明」，兼容历史旧记录。

    可选的 tail 用于把「下载」按钮并入同一行右端，避免单独占一行。
    """
    raw = str(detail or "").strip()
    if not raw:
        return f'<div class="srn-item-detail">{tail}</div>' if tail else ""
    segments = _split_top_level(raw, "；")
    chunks: List[str] = []
    for seg in segments:
        matched = _DETAIL_SEG_RE.match(seg.strip())
        if not matched:
            chunks.append(f'<span class="srn-det-lbl">{_esc(seg)}</span>')
            continue
        prefix, items_raw, total_tiers = matched.groups()
        prefix_txt = re.sub(r"第(\d+)档缺：", r"第\1优先级缺：", prefix)
        chips = "".join(_detail_chip_html(tok) for tok in _split_top_level(items_raw, "、"))
        note = (
            f'<span class="srn-det-note">全部{total_tiers}个优先级均未过</span>'
            if total_tiers else ""
        )
        chunks.append(f'<span class="srn-det-lbl">{_esc(prefix_txt)}</span>{chips}{note}')
    return f'<div class="srn-item-detail">{"".join(chunks)}{tail}</div>'


def _parse_items_from_text(text: str, ts: float) -> List[Dict[str, Any]]:
    """从旧版纯文本通知正文中解析资源列表，用于历史记录合并与结构化展示。"""
    if not text:
        return []
    merged_reason = ""
    raw_lines = text.splitlines()
    for line in raw_lines:
        matched = _QUOTE_REASON_RE.match(line.strip())
        if matched:
            merged_reason = matched.group(1).strip()
            break

    items: List[Dict[str, Any]] = []
    for line in raw_lines:
        matched = _BULLET_RE.match(line.strip())
        if not matched:
            continue
        body = matched.group(1).strip()
        if _OMITTED_RE.match(body):
            continue
        short_reason = (matched.group(2) or "").strip()
        if "｜" in body:
            site, title = body.split("｜", 1)
            site = site.strip()
            title = title.strip()
        else:
            site, title = "", body
        reason = _SHORT_TO_REASON.get(short_reason, short_reason) if short_reason else merged_reason
        items.append({
            "id": "",
            "site": site,
            "title": title,
            "reason": reason or REASON_FILTER_FALLBACK,
            "first_seen": ts,
            "last_seen": ts,
            "is_new": False,
        })
    return items


def _item_merge_key(item: Dict[str, Any]) -> str:
    """资源条目的去重键：优先 resource_id，否则按站点+标题。"""
    rid = str(item.get("id") or "").strip()
    if rid:
        return f"id:{rid}"
    site = str(item.get("site") or "").strip().lower()
    title = str(item.get("title") or "").strip().lower()
    return f"st:{site}|{title}"


def _record_merge_key(record: Dict[str, Any]) -> str:
    """订阅卡片的合并键：优先 subscribe_key，旧数据按订阅名兜底。"""
    sub_key = str(record.get("subscribe_key") or "").strip()
    if sub_key:
        return f"sk:{sub_key}"
    name = str(record.get("subscription") or "").strip().lower()
    return f"nm:{name}"


def _merge_resource_items(
    existing: List[Dict[str, Any]],
    incoming: List[Dict[str, Any]],
    mark_new: bool = False,
) -> List[Dict[str, Any]]:
    """按资源键合并两批拦截资源，保留较早首次时间并更新原因与最近时间。"""
    merged: Dict[str, Dict[str, Any]] = {}
    for raw in existing:
        if not isinstance(raw, dict):
            continue
        key = _item_merge_key(raw)
        if not key or key == "st:|":
            continue
        item = dict(raw)
        item["is_new"] = False
        merged[key] = item

    for raw in incoming:
        if not isinstance(raw, dict):
            continue
        key = _item_merge_key(raw)
        if not key or key == "st:|":
            continue
        ts_last = float(raw.get("last_seen") or time.time())
        ts_first = float(raw.get("first_seen") or ts_last)
        if key in merged:
            cur = merged[key]
            cur["site"] = str(raw.get("site") or cur.get("site") or "")
            cur["title"] = str(raw.get("title") or cur.get("title") or "")
            cur["reason"] = str(raw.get("reason") or cur.get("reason") or "")
            if raw.get("detail"):
                cur["detail"] = str(raw["detail"])
            if raw.get("url"):
                cur["url"] = str(raw["url"])
            elif not cur.get("url"):
                cur["url"] = ""
            if raw.get("id") and not cur.get("id"):
                cur["id"] = str(raw["id"])
            cur["first_seen"] = min(float(cur.get("first_seen") or ts_first), ts_first)
            cur["last_seen"] = max(float(cur.get("last_seen") or ts_last), ts_last)
            cur["is_new"] = False
        else:
            merged[key] = {
                "id": str(raw.get("id") or ""),
                "site": str(raw.get("site") or ""),
                "title": str(raw.get("title") or "未知资源"),
                "reason": str(raw.get("reason") or REASON_FILTER_FALLBACK),
                "detail": str(raw.get("detail") or ""),
                "url": str(raw.get("url") or ""),
                "first_seen": ts_first,
                "last_seen": ts_last,
                "is_new": bool(mark_new),
            }

    result = sorted(
        merged.values(),
        key=lambda x: (float(x.get("last_seen") or 0), x.get("site") or "", x.get("title") or ""),
        reverse=True,
    )
    return result[:_MAX_MERGED_ITEMS]


def _record_items(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """读取记录里的结构化资源列表，旧数据自动从 text 解析。"""
    raw_items = record.get("items")
    if isinstance(raw_items, list) and raw_items:
        return [item for item in raw_items if isinstance(item, dict)]
    ts = float(record.get("time") or time.time())
    return _parse_items_from_text(str(record.get("text") or ""), ts)


def _merge_two_records(base: Dict[str, Any], newer: Dict[str, Any], mark_new: bool = False) -> Dict[str, Any]:
    """合并两条属于同一订阅的通知记录。"""
    base_time = float(base.get("time") or 0)
    newer_time = float(newer.get("time") or 0)
    older, latest = (base, newer) if newer_time >= base_time else (newer, base)

    base_items = _record_items(older)
    newer_items = _record_items(latest)
    items = _merge_resource_items(base_items, newer_items, mark_new=mark_new)

    seen_ids = set()
    resource_ids: List[str] = []
    for source in (
        older.get("resource_ids") or [],
        latest.get("resource_ids") or [],
        [item.get("id") for item in items if item.get("id")],
    ):
        for rid in source:
            sid = str(rid or "").strip()
            if sid and sid not in seen_ids:
                seen_ids.add(sid)
                resource_ids.append(sid)

    first_time = min(
        float(older.get("first_time") or older.get("time") or newer_time),
        float(latest.get("first_time") or latest.get("time") or base_time),
    )
    latest_time = max(base_time, newer_time)
    rounds = int(older.get("rounds") or 1) + int(latest.get("rounds") or 1)
    merged_count = len(items) if items else max(
        int(older.get("count") or 0),
        int(latest.get("count") or 0),
    )
    poster = latest.get("poster") or older.get("poster")
    return {
        "id": str(older.get("id") or latest.get("id") or uuid.uuid4().hex[:12]),
        "time": latest_time,
        "first_time": first_time,
        "subscription": str(latest.get("subscription") or older.get("subscription") or "订阅"),
        "count": merged_count,
        "last_count": int(latest.get("last_count") or latest.get("count") or 0),
        "rounds": rounds,
        "text": str(latest.get("text") or older.get("text") or ""),
        "status": str(latest.get("status") or older.get("status") or "success"),
        "error": latest.get("error"),
        "channels": str(latest.get("channels") or older.get("channels") or ""),
        "poster": poster if isinstance(poster, str) else None,
        "subscribe_key": str(latest.get("subscribe_key") or older.get("subscribe_key") or ""),
        "resource_ids": resource_ids,
        "items": items,
    }


def _compact_history(history: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], bool]:
    """幂等整理历史记录：补齐 ID、结构化 items，并按订阅合并重复卡片。"""
    changed = False
    ordered = sorted(history, key=lambda item: float(item.get("time") or 0))
    by_key: Dict[str, Dict[str, Any]] = {}
    for raw in ordered:
        item = dict(raw)
        if not str(item.get("id") or ""):
            item["id"] = uuid.uuid4().hex[:12]
            changed = True
        if not isinstance(item.get("items"), list):
            item["items"] = _record_items(item)
            changed = True
        if "first_time" not in item:
            item["first_time"] = float(item.get("time") or time.time())
            changed = True
        if "rounds" not in item:
            item["rounds"] = 1
            changed = True
        if "last_count" not in item:
            item["last_count"] = int(item.get("count") or 0)
            changed = True

        key = _record_merge_key(item)
        if key in by_key:
            by_key[key] = _merge_two_records(by_key[key], item, mark_new=False)
            changed = True
        else:
            by_key[key] = item

    compacted = sorted(by_key.values(), key=lambda item: float(item.get("time") or 0))
    if len(compacted) > _MAX_HISTORY:
        compacted = compacted[-_MAX_HISTORY:]
        changed = True
    return compacted, changed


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


def _shared_cache(activity_class: Any) -> Tuple[Dict[int, Dict[str, Any]], Dict[str, Tuple[float, Any]], Any]:
    """把种子缓存挂在宿主类共享状态字典上，避免插件热重载后新旧模块各自持有不同字典。"""
    state = getattr(activity_class, _STATE_ATTR, None)
    if not isinstance(state, dict):
        state = {"instance": None}
        setattr(activity_class, _STATE_ATTR, state)
    by_run = state.setdefault("torrent_cache", {})
    by_key = state.setdefault("torrent_by_key", {})
    state.setdefault("site_names", {})
    state.setdefault("name_to_id", {})
    lock = state.setdefault("cache_lock", threading.Lock())
    return by_run, by_key, lock


def _wrap_resource(original):
    """包装订阅活动 resource()，零额外搜索地在内存中暂存被优先级规则拦截的种子对象。"""

    def wrapper(run, context, decision, reason=None):
        result = original(run, context, decision, reason)
        try:
            if str(decision) == "rejected":
                torrent = getattr(context, "torrent_info", context)
                site_id = getattr(torrent, "site", None)
                title = str(getattr(torrent, "title", ""))[:500]
                tid = getattr(torrent, "tid", None) or title
                key = hashlib.sha256(f"{site_id}:{tid}".encode()).hexdigest()[:32]
                now = time.time()
                run_id = id(run)
                state = getattr(type(run), _STATE_ATTR, None)
                by_run, by_key, lock = _shared_cache(type(run))
                with lock:
                    site_name = str(getattr(torrent, "site_name", "") or "").strip()
                    if site_id is not None and site_name and isinstance(state, dict):
                        try:
                            int_id = int(site_id)
                            state["site_names"][int_id] = site_name
                            state["name_to_id"][site_name] = int_id
                        except (TypeError, ValueError):
                            pass
                    if len(by_run) > 50 and run_id not in by_run:
                        by_run.pop(next(iter(by_run)), None)
                    cache = by_run.setdefault(run_id, {})
                    if len(cache) < 200:
                        cache[key] = torrent
                    # 所有被拦截的种子（含筛选条件/洗版拦截）都暂存，便于后续补充页面链接
                    by_key[key] = (now, torrent)
                    if len(by_key) > 300:
                        cutoff = now - 600
                        for old_k in [k for k, (ts, _) in list(by_key.items()) if ts < cutoff]:
                            by_key.pop(old_k, None)
                        if len(by_key) > 300:
                            by_key.pop(next(iter(by_key)), None)
                    by_key[key] = (now, torrent)
        except Exception as err:
            logger.warning(f"【订阅规则拦截提醒】暂存被拦截种子失败：{err}")
        return result

    wrapper.__srn_res_wrapped__ = True
    wrapper.__srn_res_ver__ = 6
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
        current_resource = getattr(SubscriptionActivityRun, "resource", None)
        if current_resource is not None and getattr(current_resource, "__srn_res_ver__", 0) < 6:
            raw_resource = getattr(current_resource, "__wrapped__", current_resource)
            SubscriptionActivityRun.resource = _wrap_resource(raw_resource)
            logger.info("【订阅规则拦截提醒】规则诊断钩子已就绪 (v6)")
        return True


class SubscribeRuleNotifier(_PluginBase):
    # 插件名称
    plugin_name = "订阅规则拦截提醒"
    # 插件描述
    plugin_desc = "订阅搜索找到匹配资源、但被过滤规则拦截未下载时，通过 QQ、企业微信（应用/群机器人 Webhook）或 MP 通知中心提醒；详情页按订阅合并展示并原地更新拦截详情。"
    # 插件图标
    plugin_icon = "QQ_A.png"
    # 插件版本
    plugin_version = "1.2.26"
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
    # 订阅命中并开始下载后，自动删除该订阅的拦截提醒记录
    _auto_clear_on_download = True
    # 资源全部入库后自动取消订阅（默认关闭）
    _auto_unsubscribe_on_imported = False
    # 入库对账定时任务 Cron（默认每 6 小时整点执行一次）
    _reconcile_cron = DEFAULT_RECONCILE_CRON
    # 需要提醒的拦截原因：rule=优先级过滤规则，filter=订阅筛选条件，best_version=洗版/升级范围
    _notify_scope: List[str] = ["rule", "filter"]
    # 同一资源的去重天数
    _dedupe_days = 30
    # 单条通知最多列出的资源数
    _max_items = 10
    # 详情页通知记录保存天数
    _history_days = 30

    def _normalize_reconcile_cron(self, value: Any) -> str:
        """校验入库对账 Cron 表达式；为空或无效时回退默认值（每 6 小时一次）。"""
        cron = " ".join(str(value or "").split()) or DEFAULT_RECONCILE_CRON
        try:
            CronTrigger.from_crontab(cron, timezone=getattr(settings, "TZ", None))
            return cron
        except (TypeError, ValueError, KeyError) as err:
            logger.warning(
                f"{self.LOG_TAG}入库对账 Cron 表达式无效：{cron}（{err}），已回退默认 {DEFAULT_RECONCILE_CRON}"
            )
            return DEFAULT_RECONCILE_CRON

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
            self._auto_clear_on_download = bool(config.get("auto_clear_on_download", True))
            self._auto_unsubscribe_on_imported = bool(config.get("auto_unsubscribe_on_imported", False))
            self._reconcile_cron = self._normalize_reconcile_cron(config.get("reconcile_cron"))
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
                "auto_clear_on_download": self._auto_clear_on_download,
                "auto_unsubscribe_on_imported": self._auto_unsubscribe_on_imported,
                "reconcile_cron": self._reconcile_cron,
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
        if not self._enabled or not (self._auto_clear_on_download or self._auto_unsubscribe_on_imported):
            return []
        try:
            trigger = CronTrigger.from_crontab(
                self._reconcile_cron,
                timezone=getattr(settings, "TZ", None),
            )
        except (TypeError, ValueError, KeyError) as err:
            logger.warning(
                f"{self.LOG_TAG}入库对账定时任务 Cron 表达式无效：{self._reconcile_cron}（{err}），已跳过注册"
            )
            return []
        return [{
            "id": "SubscribeRuleNotifierReconcile",
            "name": "订阅入库对账与自动取消订阅",
            "trigger": trigger,
            "func": self._scheduled_reconcile,
            "kwargs": {},
        }]

    def _scheduled_reconcile(self):
        """按 Cron 定时对账：清理已完成/已移除订阅的拦截记录，并按开关自动取消已全部入库的订阅。"""
        logger.info(f"{self.LOG_TAG}定时对账开始（cron={self._reconcile_cron}）")
        self._reconcile_completed_subscribes()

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
        counts = snapshot.counts or {}
        subscribe = getattr(run, "subscribe", None)
        # 订阅命中并已提交下载时，自动清理该订阅的历史拦截提醒记录及去重缓存
        if counts.get("submitted", 0) and self._auto_clear_on_download:
            self._clear_history_for_subscribe(subscribe)
        # 有资源已经通过规则或已提交下载时，下载链路并未被规则整体拦截，不再单独提醒
        if self._only_when_none_passed and (
            counts.get("qualified", 0) or counts.get("submitted", 0)
        ):
            return

        by_run, by_key, cache_lock = _shared_cache(type(run))
        with cache_lock:
            cached_torrents = by_run.pop(id(run), None) or {}
            by_key_snapshot = dict(by_key)

        rule_groups = None
        all_groups = None
        custom_rules = None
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
            detail = ""
            torrent_obj = cached_torrents.get(resource_id)
            if torrent_obj is None and resource_id in by_key_snapshot:
                torrent_obj = by_key_snapshot[resource_id][1]
            if reason == REASON_RULE and torrent_obj is not None:
                if rule_groups is None:
                    rule_groups, all_groups = self._load_rule_context(subscribe)
                    custom_rules = self._load_custom_rules()
                detail = self._diagnose_rule_rejection(
                    torrent_obj, rule_groups, all_groups,
                    subscribe=subscribe, custom_rules=custom_rules,
                )
            rejected.append({
                "id": resource_id,
                "title": str(resource.get("title") or "未知资源"),
                "site": str(resource.get("site") or ""),
                "reason": reason,
                "detail": detail,
                "url": self._page_url_source(torrent_obj) or "",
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
        rule_items = [item for item in fresh if item.get("reason") == REASON_RULE]
        diag_items = [item for item in rule_items if item.get("detail")]
        sub_name = getattr(subscribe, "name", None) or getattr(subscribe, "keyword", None) or "订阅"
        if rule_items:
            logger.info(
                f"{self.LOG_TAG}规则诊断汇总【{sub_name}】：本轮缓存 {len(cached_torrents)} 条 / 全局缓存 {len(by_key_snapshot)} 条，"
                f"本轮新增优先级拦截 {len(rule_items)} 条，成功诊断 {len(diag_items)} 条"
                + (
                    f"（生效规则组={rule_groups}, 总规则组={len(all_groups or [])}）"
                    if not diag_items else ""
                )
            )
        if diag_items:
            for entry in diag_items[:5]:
                logger.info(
                    f"{self.LOG_TAG}规则诊断【{sub_name}】{entry.get('site') or ''}｜"
                    f"{str(entry.get('title') or '')[:60]} → {entry['detail']}"
                )
        self._notify(subscribe, fresh)

    @staticmethod
    def _detail_resources(snapshot: Any) -> List[Dict[str, Any]]:
        """从订阅活动快照中取出有界资源明细。"""
        details = getattr(snapshot, "details", None)
        if not isinstance(details, dict):
            return []
        resources = details.get("resources")
        return [item for item in resources if isinstance(item, dict)] if isinstance(resources, list) else []

    def _load_rule_context(self, subscribe: Any) -> Tuple[List[str], List[Dict[str, Any]]]:
        """读取当前订阅生效的规则组名称列表以及全部用户过滤规则组配置。"""
        try:
            try:
                from app.db.oper.systemconfig import SystemConfigOper
            except Exception:
                from app.db.systemconfig_oper import SystemConfigOper
            from app.schemas.types import SystemConfigKey

            sys_cfg = SystemConfigOper()
            sub_groups = getattr(subscribe, "filter_groups", None)
            if sub_groups:
                active = list(sub_groups) if isinstance(sub_groups, (list, tuple)) else [str(sub_groups)]
            elif getattr(subscribe, "best_version", False):
                raw = sys_cfg.get(SystemConfigKey.BestVersionFilterRuleGroups)
                active = list(raw) if isinstance(raw, (list, tuple)) else []
            else:
                raw = sys_cfg.get(SystemConfigKey.SubscribeFilterRuleGroups)
                active = list(raw) if isinstance(raw, (list, tuple)) else []
            all_raw = sys_cfg.get(SystemConfigKey.UserFilterRuleGroups)
            all_groups = [g for g in (all_raw or []) if isinstance(g, dict)]
            return [str(x) for x in active if x], all_groups
        except Exception as error:
            logger.warning(f"{self.LOG_TAG}读取规则组配置失败：{error}")
            return [], []

    def _eval_single_rule(
        self,
        fm: Any,
        group: Dict[str, Any],
        token: str,
        probe: Any,
        custom_rules: Optional[Dict[str, Dict[str, Any]]] = None,
        subscribe: Any = None,
    ) -> Optional[bool]:
        """评估单个规则词是否命中（True=命中，False=未命中，None=无法判定）。"""
        tok = token.strip()
        neg = tok.startswith("!")
        core = tok[1:].strip() if neg else tok
        rule = (custom_rules or {}).get(core.upper())
        if isinstance(rule, dict):
            # 自定义规则直接按 MoviePilot FilterModule 同源语义逐项核对，避免 rust_accel 传入 metainfo_options=None 时误报
            misses = self._explain_custom_rule_misses(rule, probe, subscribe=subscribe)
            passed = not misses
            return (not passed) if neg else passed

        group_def = dict(group)
        group_def["rule_string"] = token
        # 优先走 FilterModule 同源的 Rust 加速接口
        try:
            from app.modules.filter import rust_accel

            res = rust_accel.filter_torrents(
                groups=[group_def],
                torrent_list=[probe],
                rule_set=getattr(fm, "rule_set", None),
                mediainfo=None,
                metainfo_options=None,
            )
            if res is not None:
                if isinstance(res, tuple) and len(res) == 2:
                    orders = res[0]
                else:
                    orders = res
                return bool(orders)
        except Exception:
            pass
        # 回退到 FilterModule 内部 Python 过滤实现
        py_filter = getattr(fm, "_FilterModule__filter_torrents_with_python", None)
        if callable(py_filter):
            try:
                passed = py_filter(groups=[group_def], torrent_list=[probe], mediainfo=None)
                return bool(passed)
            except Exception:
                return None
        return None

    @staticmethod
    def _normalize_media_type(value: Any) -> str:
        """把 subscribe.type / group.media_type 归一化为「电影」「电视剧」或空字符串。"""
        if value is None:
            return ""
        raw = str(getattr(value, "value", value) or "").strip()
        if not raw:
            return ""
        low = raw.lower()
        if "剧" in raw or "tv" in low or "series" in low:
            return "电视剧"
        if "影" in raw or "movie" in low or "film" in low:
            return "电影"
        return raw

    def _load_custom_rules(self) -> Dict[str, Dict[str, Any]]:
        """读取用户自定义过滤规则（id -> 规则字典），用于将 RULE1/RULE2 等 ID 映射为规则名称与体积范围。"""
        try:
            try:
                from app.db.oper.systemconfig import SystemConfigOper
            except Exception:
                from app.db.systemconfig_oper import SystemConfigOper
            from app.schemas.types import SystemConfigKey

            key = getattr(SystemConfigKey, "CustomFilterRules", None)
            if key is None:
                return {}
            raw = SystemConfigOper().get(key)
            if not isinstance(raw, (list, tuple)):
                return {}
            result: Dict[str, Dict[str, Any]] = {}
            for item in raw:
                if isinstance(item, dict) and item.get("id"):
                    result[str(item["id"]).strip().upper()] = item
            return result
        except Exception as error:
            logger.debug(f"{self.LOG_TAG}读取自定义过滤规则失败：{error}")
            return {}

    @staticmethod
    def _fmt_size(size_bytes: Any) -> str:
        """把种子字节大小格式化为易读字符串（GB/MB）。"""
        try:
            num = float(size_bytes or 0)
        except (TypeError, ValueError):
            return ""
        if num <= 0:
            return ""
        if num >= 1024 ** 3:
            return f"{num / (1024 ** 3):.1f}GB"
        if num >= 1024 ** 2:
            return f"{num / (1024 ** 2):.0f}MB"
        return f"{num / 1024:.0f}KB"

    @staticmethod
    def _fmt_size_range(size_range: str) -> str:
        """MoviePilot 自定义规则 size_range 单位为 MB（如 '5000-30720'），无单位时换算为 GB/MB 展示。"""
        raw = str(size_range or "").strip()
        if not raw:
            return ""
        if any(u in raw.upper() for u in ("G", "M", "K")):
            return raw

        def _mb_to_str(val_str: str) -> str:
            val = float(val_str)
            if val >= 1024:
                gb = val / 1024.0
                return f"{gb:.1f}".rstrip("0").rstrip(".") + "GB"
            return f"{val:.0f}MB"

        parts = [p.strip() for p in raw.split("-") if p.strip()]
        if not parts:
            return raw
        try:
            if len(parts) == 2:
                return f"{_mb_to_str(parts[0])}-{_mb_to_str(parts[1])}"
            if len(parts) == 1:
                return _mb_to_str(parts[0])
        except (TypeError, ValueError):
            pass
        return f"{raw}MB"

    @staticmethod
    def _parse_num_range(raw: Any) -> Optional[Tuple[Optional[float], Optional[float]]]:
        """解析单值（>=min）、>min、<max 或区间（min-max）配置，返回 (min_val, max_val)。"""
        text = str(raw or "").strip()
        if not text:
            return None
        try:
            if text.startswith(">"):
                return float(text[1:].strip()), None
            if text.startswith("<"):
                return 0.0, float(text[1:].strip())
            parts = [p.strip() for p in text.split("-") if p.strip()]
            if len(parts) == 1:
                return float(parts[0]), None
            if len(parts) == 2:
                return float(parts[0]), float(parts[1])
        except (TypeError, ValueError):
            return None
        return None

    @staticmethod
    def _torrent_age_minutes(pubdate: Any) -> Optional[float]:
        """把种子发布时间换算为距今分钟数。"""
        if pubdate is None or pubdate == "":
            return None
        try:
            if isinstance(pubdate, (int, float)):
                ts = float(pubdate)
            elif isinstance(pubdate, datetime):
                ts = pubdate.timestamp()
            else:
                s = str(pubdate).strip().replace("Z", "+00:00")
                try:
                    dt = datetime.fromisoformat(s)
                except ValueError:
                    dt = datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
                ts = dt.timestamp()
            return max(0.0, (time.time() - ts) / 60.0)
        except Exception:
            return None

    @classmethod
    def _explain_custom_rule_misses(
        cls,
        rule: Dict[str, Any],
        torrent: Any,
        subscribe: Any = None,
    ) -> List[str]:
        """逐项核对自定义规则子条件，只返回未通过的具体原因（体积/做种/发布时间/包含/排除）。"""
        misses: List[str] = []
        title = str(getattr(torrent, "title", "") or "")
        desc = str(getattr(torrent, "description", "") or "")
        hay = f"{title} {desc}".strip()

        # 1. 包含关键词（include）
        inc = str(rule.get("include") or "").strip()
        if inc and hay:
            try:
                if not re.search(inc, hay, re.IGNORECASE):
                    misses.append(f"缺关键词「{inc[:24]}」")
            except re.error:
                if inc.lower() not in hay.lower():
                    misses.append(f"缺关键词「{inc[:24]}」")

        # 2. 排除关键词（exclude）
        exc = str(rule.get("exclude") or "").strip()
        if exc and hay:
            try:
                m = re.search(exc, hay, re.IGNORECASE)
                if m:
                    misses.append(f"命中排除词「{m.group(0)[:20]}」")
            except re.error:
                if exc.lower() in hay.lower():
                    misses.append(f"命中排除词「{exc[:20]}」")

        # 3. 资源体积（MB）：对齐 MoviePilot __match_size，统一用 MetaInfo(title, subtitle).total_episode 计算
        size_range = str(rule.get("size_range") or "").strip()
        parsed_size = cls._parse_num_range(size_range)
        raw_size = getattr(torrent, "size", None)
        if parsed_size is not None and raw_size is not None:
            try:
                size_mb = float(raw_size) / (1024 ** 2)
                if size_mb > 0:
                    min_mb, max_mb = parsed_size
                    is_tv = cls._normalize_media_type(getattr(subscribe, "type", None)) == "电视剧"
                    ep_count = 1
                    mp_meta_used = False
                    try:
                        from app.core.metainfo import MetaInfo
                        meta = MetaInfo(title=title, subtitle=desc)
                        te = getattr(meta, "total_episode", None)
                        if te:
                            ep_count = max(1, int(te))
                            mp_meta_used = True
                    except Exception:
                        pass
                    if not mp_meta_used and is_tv:
                        ep_list = getattr(torrent, "episode_list", None)
                        if isinstance(ep_list, (list, tuple)) and len(ep_list) > 0:
                            ep_count = len(ep_list)
                        else:
                            ep_m = re.search(r"(?:E|EP)\s*(\d{1,3})\s*-\s*(?:E|EP)?\s*(\d{1,3})", title, re.IGNORECASE)
                            if ep_m and int(ep_m.group(2)) >= int(ep_m.group(1)):
                                ep_count = int(ep_m.group(2)) - int(ep_m.group(1)) + 1
                    eff_mb = size_mb / ep_count if ep_count > 1 else size_mb
                    orig_str = cls._fmt_size(raw_size)
                    eff_str = cls._fmt_size(eff_mb * (1024 ** 2))
                    range_str = cls._fmt_size_range(size_range)
                    too_small = min_mb is not None and eff_mb < min_mb
                    too_large = max_mb is not None and eff_mb > max_mb and (not is_tv or ep_count > 1)
                    if too_small or too_large:
                        if ep_count > 1 and not is_tv:
                            misses.append(f"MP按{ep_count}集均摊{eff_str}（原{orig_str}，限{range_str}）")
                        elif too_large:
                            lbl = "单集" if (is_tv and ep_count > 1) else "体积"
                            max_str = cls._fmt_size(max_mb * (1024 ** 2))
                            misses.append(f"{lbl}{eff_str}>{max_str}")
                        else:
                            lbl = f"单集{eff_str}（{ep_count}集均摊）" if (is_tv and ep_count > 1) else f"体积{eff_str}"
                            misses.append(f"{lbl}，限{range_str}")
            except (TypeError, ValueError):
                pass

        # 4. 做种人数（seeders）
        seed_range = cls._parse_num_range(rule.get("seeders"))
        raw_seeders = getattr(torrent, "seeders", None)
        if seed_range is not None and raw_seeders is not None:
            try:
                seeders = float(raw_seeders)
                min_s, max_s = seed_range
                s_txt = f"{int(seeders)}" if seeders.is_integer() else f"{seeders:.1f}"
                if min_s is not None and seeders < min_s:
                    min_txt = f"{int(min_s)}" if min_s.is_integer() else f"{min_s:.1f}"
                    misses.append(f"做种{s_txt}<{min_txt}")
                elif max_s is not None and seeders > max_s:
                    max_txt = f"{int(max_s)}" if max_s.is_integer() else f"{max_s:.1f}"
                    misses.append(f"做种{s_txt}>{max_txt}")
            except (TypeError, ValueError):
                pass

        # 5. FREE/促销系数（downloadvolumefactor）
        dlv_rule = rule.get("downloadvolumefactor")
        if dlv_rule is not None and dlv_rule != "":
            raw_dlv = getattr(torrent, "downloadvolumefactor", None)
            if raw_dlv is None or str(raw_dlv) != str(dlv_rule):
                misses.append(f"促销系数{raw_dlv}!={dlv_rule}")

        # 6. 发布时间（分钟）
        pub_range = cls._parse_num_range(rule.get("publish_time"))
        if pub_range is not None:
            age_min = cls._torrent_age_minutes(getattr(torrent, "pubdate", None))
            if age_min is not None:
                min_m, max_m = pub_range
                if min_m is not None and age_min < min_m:
                    misses.append(f"发布{age_min:.0f}分钟<{min_m:.0f}分钟")
                elif max_m is not None and age_min > max_m:
                    misses.append(f"发布{age_min:.0f}分钟>{max_m:.0f}分钟")

        return misses

    @classmethod
    def _human_rule_token(
        cls,
        token: str,
        custom_rules: Optional[Dict[str, Dict[str, Any]]] = None,
        torrent: Any = None,
        subscribe: Any = None,
    ) -> str:
        """给内置规则补充中文说明，并将自定义规则 ID 映射为规则名称与具体未过的子条件。"""
        labels = {
            "FREE": "免费(FREE)",
            "CNSUB": "中字(CNSUB)",
            "SPECSUB": "特效字幕(SPECSUB)",
            "BLURAY": "蓝光(BLURAY)",
            "REMUX": "REMUX",
            "DOLBY": "杜比(DOLBY)",
            "DV": "杜比视界(DV)",
            "HDR": "HDR",
            "CN": "国语(CN)",
            "ZH": "中文(ZH)",
            "!CAM": "非枪版(!CAM)",
            "!TS": "非TS(!TS)",
        }
        tok = token.strip()
        upper = tok.upper()
        if upper in labels:
            return labels[upper]

        neg = tok.startswith("!")
        core = tok[1:].strip() if neg else tok
        rule = (custom_rules or {}).get(core.upper())
        if isinstance(rule, dict):
            name = str(rule.get("name") or core).strip()
            prefix = f"非「{name}」" if neg else name
            if not neg and torrent is not None:
                misses = cls._explain_custom_rule_misses(rule, torrent, subscribe=subscribe)
                if misses:
                    return f"{prefix}（{'；'.join(misses)}）"
                # 未命中常见子条件时，展示实际关键属性值（体积/做种/促销），避免误导并便于排查
                facts: List[str] = []
                size_range = str(rule.get("size_range") or "").strip()
                size_str = cls._fmt_size(getattr(torrent, "size", None))
                if (size_range or any(kw in name.lower() for kw in ("体积", "大小", "size", "gb", "mb"))) and size_str:
                    if size_range:
                        facts.append(f"体积{size_str}，限{cls._fmt_size_range(size_range)}")
                    else:
                        facts.append(f"体积{size_str}")
                if rule.get("seeders") not in (None, ""):
                    raw_s = getattr(torrent, "seeders", None)
                    facts.append(f"做种{raw_s if raw_s not in (None, '') else '无'}(要求≥{rule.get('seeders')})")
                if rule.get("publish_time") not in (None, ""):
                    age = cls._torrent_age_minutes(getattr(torrent, "pubdate", None))
                    if age is not None:
                        facts.append(f"发布{age:.0f}分")
                if rule.get("downloadvolumefactor") not in (None, ""):
                    facts.append(f"促销{getattr(torrent, 'downloadvolumefactor', None)}")
                if facts:
                    return f"{prefix}（{'；'.join(facts)}）"
            return prefix
        return tok

    def _eval_rule_expr(
        self,
        fm: Any,
        group: Dict[str, Any],
        expr: str,
        torrent: Any,
        custom_rules: Optional[Dict[str, Dict[str, Any]]] = None,
        subscribe: Any = None,
    ) -> Optional[bool]:
        """评估单条规则表达式（兼容外层括号及 `|` 或运算分支）。"""
        import copy

        s = expr.strip()
        while s.startswith("(") and s.endswith(")"):
            depth = 0
            balanced = True
            for i, ch in enumerate(s):
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0 and i < len(s) - 1:
                        balanced = False
                        break
            if balanced:
                s = s[1:-1].strip()
            else:
                break

        # 顶层按 `|` 拆分为或分支，任一命中即算通过
        parts: List[str] = []
        buf: List[str] = []
        depth = 0
        for ch in s:
            if ch == "(":
                depth += 1
            elif ch == ")" and depth > 0:
                depth -= 1
            if ch == "|" and depth == 0:
                part = "".join(buf).strip()
                if part:
                    parts.append(part)
                buf = []
            else:
                buf.append(ch)
        tail = "".join(buf).strip()
        if tail:
            parts.append(tail)

        if len(parts) > 1:
            results = [self._eval_single_rule(fm, group, part, copy.copy(torrent), custom_rules=custom_rules, subscribe=subscribe) for part in parts]
            if any(r is True for r in results):
                return True
            if all(r is False for r in results):
                return False
            return None
        return self._eval_single_rule(fm, group, s, copy.copy(torrent), custom_rules=custom_rules, subscribe=subscribe)

    def _diagnose_rule_rejection(
        self,
        torrent: Any,
        active_groups: List[str],
        all_groups: List[Dict[str, Any]],
        subscribe: Any = None,
        custom_rules: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> str:
        """零额外搜索地复用 MoviePilot FilterModule，按媒体类型过滤规则组并定位最接近档位的缺失条件。"""
        if not active_groups or torrent is None:
            return ""
        try:
            import copy
            from app.modules.filter import FilterModule

            fm = FilterModule()
            group_map = {str(g.get("name") or ""): g for g in (all_groups or [])}
            sub_type = self._normalize_media_type(getattr(subscribe, "type", None))

            # 按订阅媒体类型过滤无关规则组（例如电影跳过「电视剧」规则组）
            target_groups: List[str] = []
            for gname in active_groups:
                grp = group_map.get(gname)
                gtype = self._normalize_media_type((grp or {}).get("media_type"))
                if sub_type and gtype and gtype != sub_type:
                    continue
                target_groups.append(gname)
            if not target_groups:
                target_groups = list(active_groups)

            notes: List[str] = []
            for gname in target_groups:
                group = group_map.get(gname)
                rule_string = str((group or {}).get("rule_string") or "").strip()
                group_ok: Optional[bool] = None
                if group and rule_string:
                    group_ok = self._eval_single_rule(fm, group, rule_string, copy.copy(torrent))
                if group_ok is None:
                    try:
                        group_passed = fm.filter_torrents(rule_groups=[gname], torrent_list=[copy.copy(torrent)])
                        group_ok = bool(group_passed)
                    except Exception as group_err:
                        logger.warning(f"{self.LOG_TAG}规则组「{gname}」诊断调用失败：{group_err}")
                        continue
                if group_ok:
                    continue

                if not group or not rule_string:
                    notes.append(f"未通过规则组「{gname}」")
                    continue

                tiers = [t.strip() for t in rule_string.split(">") if t.strip()]
                tier_misses: List[Tuple[int, List[str]]] = []
                for idx, tier in enumerate(tiers, start=1):
                    tokens = [tok.strip() for tok in tier.split("&") if tok.strip()]
                    missed: List[str] = []
                    for tok in tokens:
                        ok = self._eval_rule_expr(fm, group, tok, torrent, custom_rules=custom_rules, subscribe=subscribe)
                        if ok is False:
                            missed.append(self._human_rule_token(tok, custom_rules=custom_rules, torrent=torrent, subscribe=subscribe))
                    if missed:
                        tier_misses.append((idx, missed))

                if tier_misses:
                    # 优先展示缺失条件最少的那一档（最接近命中的原因）
                    best_idx, best_missed = min(tier_misses, key=lambda x: (len(x[1]), x[0]))
                    miss_txt = "、".join(best_missed[:5])
                    if len(tiers) > 1:
                        notes.append(f"规则组「{gname}」第{best_idx}档缺：{miss_txt}（共{len(tiers)}档均未过）")
                    else:
                        notes.append(f"规则组「{gname}」缺：{miss_txt}")
                else:
                    notes.append(f"未通过规则组「{gname}」")
            text = "；".join(notes)
            return text[:180] + ("…" if len(text) > 180 else "")
        except Exception as error:
            logger.warning(f"{self.LOG_TAG}规则诊断失败：{error}")
            return ""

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
            {
                "path": "/download",
                "endpoint": self.download_resource,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "把选中的拦截资源提交给 MoviePilot 下载链下载",
            },
            {
                "path": "/resolve",
                "endpoint": self.resolve_resource,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "按需解析单条资源的种子详情页地址",
            },
            {
                "path": "/download_info",
                "endpoint": self.download_info,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "按需恢复单条资源的完整种子信息，供下载确认界面使用",
            },
        ]

    def clear_cache(self, payload: Optional[Dict[str, Any]] = Body(default=None)) -> Dict[str, Any]:
        """删除详情页记录。

        传入 ids 时只删除选中的订阅合并卡片，并同步清除该卡片下所有关联资源的去重缓存，
        删除后这些资源可以再次提醒；不传 ids（或传空列表）时清空全部记录与缓存。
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
                f"{self.LOG_TAG}已删除 {len(removed)} 个订阅卡片，"
                f"同步清除 {dedupe_cleared} 条去重缓存"
            )
            return {"success": True, "removed": len(removed), "dedupe_cleared": dedupe_cleared}
        except Exception as error:
            logger.error(f"{self.LOG_TAG}删除通知记录失败：{error}")
            return {"success": False, "message": str(error)}

    def _clear_history_for_subscribe(self, subscribe: Any) -> int:
        """订阅命中并提交下载后，自动删除该订阅的拦截提醒记录并回收去重缓存。"""
        if subscribe is None:
            return 0
        target_key = _subscribe_key(subscribe)
        target_name = str(getattr(subscribe, "name", None) or getattr(subscribe, "keyword", None) or "").strip()
        try:
            with _HISTORY_LOCK:
                history = self._load_history()
                if not history:
                    return 0
                kept: List[Dict[str, Any]] = []
                removed: List[Dict[str, Any]] = []
                for item in history:
                    item_key = str(item.get("subscribe_key") or "").strip()
                    item_name = str(item.get("subscription") or "").strip()
                    matched = bool(
                        (target_key and item_key and item_key == target_key)
                        or (not item_key and target_name and item_name == target_name)
                    )
                    if matched:
                        removed.append(item)
                    else:
                        kept.append(item)
                if not removed:
                    return 0
                self.save_data("notify_history", kept)
                dedupe_cleared = self._forget_notified(removed)
            logger.info(
                f"{self.LOG_TAG}订阅「{target_name or target_key}」已命中下载，"
                f"自动删除 {len(removed)} 条拦截提醒记录（同步清除 {dedupe_cleared} 条去重缓存）"
            )
            return len(removed)
        except Exception as error:
            logger.warning(f"{self.LOG_TAG}自动清理订阅「{target_name or target_key}」拦截记录失败：{error}")
            return 0

    def _load_active_subscribe_keys(self) -> Optional[Tuple[set, set, bool]]:
        """读取 MoviePilot 当前未完成的订阅键集合。

        返回 (active_keys, active_names, has_activity_key)；异常或接口不可用时返回 None，
        避免误删任何拦截记录。
        """
        try:
            from app.db.subscribe_oper import SubscribeOper

            subs = SubscribeOper().list()
            if subs is None:
                return None
            active_keys = set()
            active_names = set()
            has_activity_key = False
            for sub in subs:
                state = str(getattr(sub, "state", "") or "").strip().upper()
                if state in ("C", "COMPLETED", "DONE"):
                    continue
                # 剧集总集数 > 0 且缺失集数 <= 0（含洗版订阅保持 R 状态的情况），视为已下载完成并入库
                total_ep = getattr(sub, "total_episode", None)
                lack_ep = getattr(sub, "lack_episode", None)
                try:
                    if (
                        total_ep is not None
                        and lack_ep is not None
                        and int(total_ep) > 0
                        and int(lack_ep) <= 0
                    ):
                        if self._auto_unsubscribe_on_imported:
                            sub_id = getattr(sub, "id", None)
                            sub_name = str(getattr(sub, "name", "") or getattr(sub, "keyword", "") or sub_id)
                            if sub_id is not None:
                                try:
                                    SubscribeOper().delete(sub_id)
                                    logger.info(f"{self.LOG_TAG}订阅「{sub_name}」(id={sub_id}) 已全部入库，已自动取消订阅")
                                except Exception as del_err:
                                    logger.warning(f"{self.LOG_TAG}自动取消订阅「{sub_name}」(id={sub_id}) 失败：{del_err}")
                        continue
                except (TypeError, ValueError):
                    pass
                raw_activity_key = getattr(sub, "activity_key", None)
                if raw_activity_key:
                    has_activity_key = True
                    active_keys.add(str(raw_activity_key).strip())
                sub_id = getattr(sub, "id", None)
                if sub_id is not None and str(sub_id).strip():
                    active_keys.add(f"id:{sub_id}")
                for field in ("name", "keyword"):
                    val = str(getattr(sub, field, "") or "").strip().lower()
                    if val:
                        active_names.add(val)
            return active_keys, active_names, has_activity_key
        except Exception as error:
            logger.warning(f"{self.LOG_TAG}读取活跃订阅列表失败，跳过自动对账清理：{error}")
            return None

    def _reconcile_completed_subscribes(self) -> int:
        """对账清理已完成下载入库或已从订阅列表移除的拦截记录（可选同时自动取消订阅）。"""
        if not self._auto_clear_on_download and not self._auto_unsubscribe_on_imported:
            return 0
        active = self._load_active_subscribe_keys()
        if active is None or not self._auto_clear_on_download:
            return 0
        active_keys, active_names, has_activity_key = active
        try:
            with _HISTORY_LOCK:
                history = self._load_history()
                if not history:
                    return 0
                kept: List[Dict[str, Any]] = []
                removed: List[Dict[str, Any]] = []
                for item in history:
                    item_key = str(item.get("subscribe_key") or "").strip()
                    item_name = str(item.get("subscription") or "").strip().lower()
                    if item_key.startswith("id:"):
                        still_active = item_key in active_keys
                    elif item_key and has_activity_key:
                        still_active = item_key in active_keys
                    elif item_name:
                        still_active = item_name in active_names
                    else:
                        still_active = True
                    if still_active:
                        kept.append(item)
                    else:
                        removed.append(item)
                if not removed:
                    return 0
                self.save_data("notify_history", kept)
                dedupe_cleared = self._forget_notified(removed)
            names = "、".join(
                str(item.get("subscription") or item.get("subscribe_key") or "未知")
                for item in removed[:5]
            )
            logger.info(
                f"{self.LOG_TAG}对账发现 {len(removed)} 条订阅已完成或已移除（{names}），"
                f"已自动删除拦截记录并清除 {dedupe_cleared} 条去重缓存"
            )
            return len(removed)
        except Exception as error:
            logger.warning(f"{self.LOG_TAG}对账清理已完成订阅记录失败：{error}")
            return 0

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
                items,
            ),
            daemon=True,
            name="SubscribeRuleNotifier",
        ).start()

    def _format_body(self, items: List[Dict[str, Any]]) -> str:
        """拼装正文：原生无序列表 + 引用块，QQ 与企业微信的 Markdown 均能正常渲染。"""
        total = len(items)
        shown = items[: self._max_items]
        reasons = {str(item.get("reason") or "") for item in shown}
        merged_reason = reasons.pop() if len(reasons) == 1 and total == len(shown) else ""
        details = {str(item.get("detail") or "").strip() for item in items}
        merged_detail = next(iter(details)) if len(details) == 1 and "" not in details else ""

        lines = [f"本轮找到 {total} 个匹配资源，均未命中下载规则：", ""]
        for item in shown:
            site = str(item.get("site") or "").strip()
            title = str(item.get("title") or "").strip()
            line = f"- {site}｜{title}" if site else f"- {title}"
            if not merged_reason:
                reason = str(item.get("reason") or "")
                line += f"〔{_REASON_SHORT.get(reason, reason)}〕"
            lines.append(line)
            detail = str(item.get("detail") or "").strip()
            if detail and not merged_detail:
                lines.append(f"  ↳ {detail}")
        if total > len(shown):
            lines.append(f"- 另有 {total - len(shown)} 个资源未列出")

        lines.append("")
        if merged_reason:
            lines.append(f"> 拦截原因：{merged_reason}")
        if merged_detail:
            lines.append(f"> 拦截详情：{merged_detail}")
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
                          subscribe_key: str, resource_ids: List[str],
                          items: Optional[List[Dict[str, Any]]] = None) -> None:
        """按选择的多渠道推送，并按订阅合并写入详情页记录。"""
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
            items,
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

    def _locate_entry(
        self, payload: Optional[Dict[str, Any]]
    ) -> Tuple[Optional[List[Dict[str, Any]]], Optional[Dict[str, Any]], Optional[Dict[str, Any]], str]:
        """按 record_id + index 定位历史记录中的资源条目。"""
        if not isinstance(payload, dict):
            return None, None, None, ""
        record_id = str(payload.get("record_id") or "")
        try:
            index = int(payload.get("index", -1))
        except (TypeError, ValueError):
            index = -1
        if not record_id or index < 0:
            return None, None, None, ""
        history = self._load_history()
        record = next(
            (item for item in history if str(item.get("id") or "") == record_id),
            None,
        )
        if record is None:
            return None, None, None, ""
        items = _record_items(record)
        if index >= len(items):
            return None, None, None, ""
        return history, record, items[index], record_id

    def resolve_resource(self, payload: Optional[Dict[str, Any]] = Body(default=None)) -> Dict[str, Any]:
        """按需解析单条资源的种子详情页地址，拿到后写回历史记录。"""
        history, _record, entry, record_id = self._locate_entry(payload)
        if entry is None:
            return {"success": False, "message": "资源不存在或已删除"}
        current = self._safe_url(entry.get("url"))
        if current and not self._is_download_link(current):
            return {"success": True, "page_url": current}
        torrent = self._lookup_torrent(entry, record_id)
        page_url = self._page_url_source(torrent) or ""
        if page_url:
            entry["url"] = page_url
            if history is not None:
                with _HISTORY_LOCK:
                    self.save_data("notify_history", history)
        return {"success": True, "page_url": page_url}

    def download_info(self, payload: Optional[Dict[str, Any]] = Body(default=None)) -> Dict[str, Any]:
        """按需恢复完整 TorrentInfo，供下载确认界面展示并提交 MoviePilot 下载 API。"""
        history, _record, entry, record_id = self._locate_entry(payload)
        if entry is None:
            return {"success": False, "message": "资源不存在或已删除"}
        torrent = self._lookup_torrent(entry, record_id)
        enclosure = self._download_url_source(torrent)
        if not enclosure:
            return {"success": False, "message": "未找到有效种子下载链接，请重新触发一次订阅搜索后再试"}
        raw = torrent.to_dict() if hasattr(torrent, "to_dict") else {}
        if not isinstance(raw, dict) or not raw:
            raw = dict(vars(torrent)) if hasattr(torrent, "__dict__") else {}
        safe: Dict[str, Any] = {}
        for key, value in raw.items():
            if key in ("site_cookie", "search_resource_id"):
                continue
            if hasattr(value, "value"):
                value = value.value
            if value is None or isinstance(value, (str, int, float, bool, list, dict)):
                safe[key] = value
        safe["title"] = safe.get("title") or str(entry.get("title") or "")
        safe["site_name"] = safe.get("site_name") or str(entry.get("site") or "")
        safe["enclosure"] = enclosure
        page_url = self._page_url_source(torrent)
        if page_url:
            safe["page_url"] = page_url
            if (entry.get("url") or "") != page_url:
                entry["url"] = page_url
                if history is not None:
                    with _HISTORY_LOCK:
                        self.save_data("notify_history", history)
        return {"success": True, "torrent": safe, "site": safe["site_name"]}

    def download_resource(self, payload: Optional[Dict[str, Any]] = Body(default=None)) -> Dict[str, Any]:
        """详情页单条「下载」：恢复完整 TorrentInfo 后直接调用 MoviePilot 下载链。"""
        if not isinstance(payload, dict):
            return {"success": False, "message": "请求参数无效"}
        record_id = str(payload.get("record_id") or "")
        try:
            index = int(payload.get("index", -1))
        except (TypeError, ValueError):
            index = -1
        if not record_id or index < 0:
            return {"success": False, "message": "未指定要下载的资源"}
        record = next(
            (item for item in self._load_history() if str(item.get("id") or "") == record_id),
            None,
        )
        if record is None:
            return {"success": False, "message": "记录不存在或已删除"}
        items = _record_items(record)
        if index >= len(items):
            return {"success": False, "message": "资源不存在或已删除"}
        entry = items[index]
        torrent = self._lookup_torrent(entry, record_id)
        enclosure = self._download_url_source(torrent)
        if not enclosure:
            return {"success": False, "message": "未找到有效种子下载链接，请重新触发一次订阅搜索后再试"}
        try:
            from app.chain.download import DownloadChain
            from app.chain.media import MediaChain
            from app.domain.context import Context, MediaInfo, TorrentInfo
            from app.domain.metainfo import MetaInfo
            from app.schemas.types import MediaType

            if not isinstance(torrent, TorrentInfo):
                raw = torrent.to_dict() if hasattr(torrent, "to_dict") else {}
                torrent = TorrentInfo().from_dict(raw)
                torrent.enclosure = enclosure
            title = str(entry.get("title") or torrent.title or "")
            meta = MetaInfo(title=torrent.title or title, subtitle=torrent.description)
            media = MediaChain().recognize_by_meta(meta, obtain_images=False)
            if media is None:
                try:
                    media_type = MediaType(torrent.category)
                except (TypeError, ValueError):
                    media_type = meta.type or MediaType.UNKNOWN
                if media_type == MediaType.COLLECTION:
                    media_type = MediaType.MOVIE
                if media_type not in (MediaType.MOVIE, MediaType.TV):
                    media_type = MediaType.UNKNOWN
                media = MediaInfo(
                    type=media_type,
                    title=meta.name or torrent.title or title,
                    year=str(meta.year) if meta.year is not None else None,
                )
            context = Context(meta_info=meta, media_info=media, torrent_info=torrent)
            result = DownloadChain().download_single(
                context=context,
                source="Manual",
                user_specified=True,
                return_detail=True,
            )
            did, detail = result if isinstance(result, tuple) else (result, "")
            if not did:
                return {"success": False, "message": str(detail or "下载器未接受该任务")[:200]}
            logger.info(
                f"{self.LOG_TAG}详情页手动下载【{record.get('subscription') or ''}】"
                f"{torrent.title or title} → {did}"
            )
            return {"success": True, "download_id": str(did), "message": "已提交下载"}
        except Exception as error:
            logger.error(f"{self.LOG_TAG}详情页手动下载失败：{error}")
            return {"success": False, "message": f"下载提交异常：{error}"[:200]}

    def _push_records(self, records: List[Dict[str, Any]]) -> Dict[str, Any]:
        """逐条重新投递，返回成功条数与失败明细。"""
        sent = 0
        failed: List[str] = []
        for item in records:
            name = str(item.get("subscription") or "订阅")
            text = str(item.get("text") or "")
            poster = item.get("poster") if isinstance(item.get("poster"), str) else None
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
        """通过企业微信群机器人 Webhook 推送 Markdown 消息。"""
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
            with _HISTORY_LOCK:
                data = self.get_data("notify_history")
                if not isinstance(data, list):
                    return
                kept, _ = _compact_history(self._load_history())
                if len(kept) != len(data):
                    self.save_data("notify_history", kept)
        except Exception as error:
            logger.error(f"{self.LOG_TAG}清理通知历史失败：{error}")

    def _record_history(self, subscription: str, count: int, text: str,
                        status: str, error_message: Optional[str],
                        channels: str, poster: Optional[str],
                        subscribe_key: str = "",
                        resource_ids: Optional[List[str]] = None,
                        items: Optional[List[Dict[str, Any]]] = None) -> None:
        """按订阅合并写入通知记录：同一订阅原地更新详情，资源按 ID 去重合并。"""
        now = time.time()
        structured_items = []
        for raw in (items or []):
            if isinstance(raw, dict):
                structured_items.append({
                    "id": str(raw.get("id") or ""),
                    "site": str(raw.get("site") or ""),
                    "title": str(raw.get("title") or "未知资源"),
                    "reason": str(raw.get("reason") or REASON_FILTER_FALLBACK),
                    "detail": str(raw.get("detail") or ""),
                    "url": str(raw.get("url") or ""),
                    "first_seen": now,
                    "last_seen": now,
                    "is_new": True,
                })
        if not structured_items:
            structured_items = _parse_items_from_text(text, now)

        incoming: Dict[str, Any] = {
            "id": uuid.uuid4().hex[:12],
            "time": now,
            "first_time": now,
            "subscription": subscription,
            "count": len(structured_items) or int(count),
            "last_count": int(count),
            "rounds": 1,
            "text": text,
            "status": status,
            "error": error_message,
            "channels": channels,
            "poster": poster if isinstance(poster, str) else None,
            "subscribe_key": subscribe_key,
            "resource_ids": list(resource_ids or []),
            "items": structured_items,
        }
        try:
            with _HISTORY_LOCK:
                history, _ = _compact_history(self._load_history())
                merge_key = _record_merge_key(incoming)
                merged_idx = -1
                for idx, cur in enumerate(history):
                    if _record_merge_key(cur) == merge_key:
                        merged_idx = idx
                        break
                if merged_idx >= 0:
                    history[merged_idx] = _merge_two_records(
                        history[merged_idx], incoming, mark_new=True
                    )
                else:
                    history.append(incoming)
                history.sort(key=lambda item: float(item.get("time") or 0))
                history = history[-_MAX_HISTORY:]
                self.save_data("notify_history", history)
        except Exception as error:
            logger.error(f"{self.LOG_TAG}记录通知历史失败：{error}")

    def _ensure_history_ids(self, reconcile: bool = False) -> List[Dict[str, Any]]:
        """幂等补齐旧记录 ID、结构化明细并按订阅合并重复卡片，可选对账清理已完成订阅。"""
        if reconcile:
            self._reconcile_completed_subscribes()
        with _HISTORY_LOCK:
            history, changed = _compact_history(self._load_history())
            if changed:
                self.save_data("notify_history", history)
        return history

    @staticmethod
    def _is_download_link(url: Any) -> bool:
        """识别种子下载直链或临时签名链接，避免把下载链接当成详情页地址。"""
        if not isinstance(url, str):
            return True
        value = url.strip().lower()
        if not value.startswith(("http://", "https://")):
            return True
        for module in ("app.application.site.protocol", "app.domain.torrent"):
            try:
                from importlib import import_module
                checker = getattr(import_module(module), "is_expiring_download_url", None)
                if checker is not None and checker(value):
                    return True
                break
            except Exception:
                continue
        try:
            parsed = urlsplit(value)
        except ValueError:
            return True
        path = parsed.path
        try:
            params = parse_qs(parsed.query)
        except ValueError:
            params = {}
        if path.endswith(".torrent") or "/download" in path or "download.php" in path:
            return True
        if any(key in params for key in ("passkey", "authkey", "download")):
            return True
        if "t" in params and "sign" in params:
            return True
        return False

    def _page_url_source(self, torrent: Any) -> Optional[str]:
        """只从 page_url 提取种子详情页地址，绝不回退 enclosure 下载直链。"""
        if torrent is None:
            return None
        value = getattr(torrent, "page_url", None)
        if not isinstance(value, str):
            return None
        value = value.strip()
        if not value.startswith(("http://", "https://")) or self._is_download_link(value):
            return None
        return value[:1000]

    @staticmethod
    def _download_url_source(torrent: Any) -> Optional[str]:
        """提取种子下载直链或磁力链接，只有它才用于提交下载。"""
        if torrent is None:
            return None
        value = getattr(torrent, "enclosure", None)
        if not isinstance(value, str):
            return None
        value = value.strip()
        if value.startswith("magnet:") or value.startswith(("http://", "https://")):
            return value[:1000]
        return None

    def _safe_url(self, url: Any) -> Optional[str]:
        """安全过滤种子页面地址，只允许 http/https。"""
        if not isinstance(url, str):
            return None
        value = url.strip()
        if not value.lower().startswith(("http://", "https://")):
            return None
        return value[:1000]

    def _site_info_map(self) -> Dict[str, Dict[str, Any]]:
        """建立站点展示名、数字 ID 到站点域名与 ID 的映射（内存快照 + 宿主索引）。"""
        now = time.time()
        cached = getattr(self, "_site_info_cache", None)
        if cached and now - cached[0] < 300:
            return cached[1]
        mapping: Dict[str, Dict[str, Any]] = {}
        try:
            from app.application.subscription.activity import SubscriptionActivityRun
            state = getattr(SubscriptionActivityRun, _STATE_ATTR, None)
            if isinstance(state, dict) and isinstance(state.get("site_names"), dict):
                for raw_id, name in state["site_names"].items():
                    try:
                        int_id = int(raw_id)
                    except (TypeError, ValueError):
                        continue
                    info = {"id": int_id, "domain": "", "name": str(name or "").strip()}
                    if info["name"]:
                        mapping.setdefault(info["name"], info)
                    mapping.setdefault(str(int_id), info)
        except Exception:
            pass
        try:
            from app.application.site.sites import SitesHelper
            for item in SitesHelper().get_indexers() or []:
                if not isinstance(item, dict):
                    continue
                try:
                    int_id = int(item.get("id"))
                except (TypeError, ValueError):
                    continue
                name = str(item.get("name") or "").strip()
                domain = str(item.get("domain") or "").strip()
                info = {"id": int_id, "domain": domain, "name": name}
                if domain:
                    mapping[str(int_id)] = info
                    if name:
                        mapping[name] = info
                elif name and name not in mapping:
                    mapping[name] = info
        except Exception as error:
            logger.debug(f"{self.LOG_TAG}读取站点索引映射失败：{error}")
        self._site_info_cache = (now, mapping)
        return mapping

    def _site_name_map(self) -> Dict[str, int]:
        """建立站点展示名到 MoviePilot 站点数字 ID 的映射。"""
        return {
            name: info["id"]
            for name, info in self._site_info_map().items()
            if info.get("id") is not None and not name.isdigit()
        }

    def _lookup_torrent(self, item: Dict[str, Any], record_id: str = "",
                        allow_network: bool = True) -> Optional[Any]:
        """按资源 ID 优先读内存缓存，未命中时按站点+标题重搜恢复完整 TorrentInfo。"""
        now = time.time()
        cache = getattr(self, "_torrent_lookup_cache", None)
        lock = getattr(self, "_torrent_lookup_lock", None)
        if cache is None or lock is None:
            cache = cache if isinstance(cache, dict) else {}
            lock = lock if isinstance(lock, threading.Lock) else threading.Lock()
            self._torrent_lookup_cache = cache
            self._torrent_lookup_lock = lock
        rid = str(item.get("id") or record_id or "")
        if rid:
            with lock:
                hit = cache.get(rid)
            if hit and now - hit[0] < 300:
                return hit[1]
        try:
            from app.application.subscription.activity import SubscriptionActivityRun
            state = getattr(SubscriptionActivityRun, _STATE_ATTR, None)
            if isinstance(state, dict) and rid:
                hit = (state.get("torrent_by_key") or {}).get(rid)
                if isinstance(hit, tuple) and len(hit) == 2 and hit[1] is not None:
                    with lock:
                        cache[rid] = (now, hit[1])
                    return hit[1]
        except Exception as error:
            logger.debug(f"{self.LOG_TAG}读取种子共享缓存失败：{error}")

        if not allow_network:
            return None
        title = str(item.get("title") or "").strip()
        site_name = str(item.get("site") or "").strip()
        info_map = self._site_info_map()
        info = info_map.get(site_name) if site_name else None
        if info is None or not info.get("domain"):
            info = info_map.get(str(item.get("site_id") or ""))
        if not title or info is None or not info.get("domain"):
            return None
        domain = info["domain"]

        def _browse() -> List[Any]:
            from app.chain.torrents import TorrentsChain
            return asyncio.run(
                TorrentsChain().async_browse(domain=domain, keyword=title, page=0)
            ) or []

        try:
            torrents = _BROWSE_POOL.submit(_browse).result(timeout=15) or []
        except FutureTimeoutError:
            logger.warning(f"{self.LOG_TAG}按需重搜站点种子超时（{site_name}）")
            return None
        except Exception as error:
            logger.warning(f"{self.LOG_TAG}按需重搜站点种子失败（{site_name}）：{error}")
            return None
        want = re.sub(r"\s+", " ", title).strip().lower()
        torrent = None
        for candidate in torrents:
            if re.sub(r"\s+", " ", str(getattr(candidate, "title", "") or "")).strip().lower() == want:
                torrent = candidate
                break
        if torrent is None:
            return None
        with lock:
            if rid:
                cache[rid] = (now, torrent)
            if len(cache) > 200:
                for old_k in [k for k, (ts, _) in list(cache.items()) if now - ts >= 300]:
                    cache.pop(old_k, None)
        return torrent

    def _backfill_page_urls(self, records: List[Dict[str, Any]]) -> None:
        """零网络回填：仅用内存缓存补齐详情页地址，保证详情页首屏秒开。"""
        changed = False
        for rec in records[:_PAGE_SIZE]:
            for entry in _record_items(rec):
                current = self._safe_url(entry.get("url"))
                if current and not self._is_download_link(current):
                    continue
                rid = str(entry.get("id") or rec.get("id") or "")
                torrent = self._lookup_torrent(entry, rid, allow_network=False)
                new_url = self._page_url_source(torrent) if torrent is not None else ""
                if new_url and (entry.get("url") or "") != new_url:
                    entry["url"] = new_url
                    changed = True
        if changed:
            with _HISTORY_LOCK:
                self.save_data("notify_history", records)

    def _render_card_html(self, item: Dict[str, Any]) -> str:
        """渲染单个订阅的合并拦截卡片 HTML（全部用户文本严格转义）。"""
        record_id = _esc(item.get("id") or "")
        failed = item.get("status") != "success"
        status_key = "failed" if failed else "success"
        ts = float(item.get("time") or 0)
        first_ts = float(item.get("first_time") or ts)
        rounds = int(item.get("rounds") or 1)
        last_count = int(item.get("last_count") or 0)
        sub_name = str(item.get("subscription") or "订阅")
        channels = str(item.get("channels") or "")
        error_msg = str(item.get("error") or "").strip() if failed else ""
        items = _record_items(item)
        total_items = len(items) if items else int(item.get("count") or 0)

        poster = item.get("poster")
        if isinstance(poster, str) and poster.startswith(("http://", "https://")):
            poster_html = (
                f'<img class="srn-poster-img" src="{_esc(poster)}" '
                f'alt="" loading="lazy" referrerpolicy="no-referrer">'
            )
        else:
            poster_html = '<div class="srn-poster-empty">无图</div>'

        search_parts = [sub_name, channels]
        for entry in items:
            search_parts.append(str(entry.get("site") or ""))
            search_parts.append(str(entry.get("title") or ""))
            search_parts.append(str(entry.get("reason") or ""))
            search_parts.append(str(entry.get("detail") or ""))
            search_parts.append(str(entry.get("url") or ""))
        search_attr = _esc(" ".join(search_parts).lower())

        badge_cls = "srn-badge-err" if failed else "srn-badge-ok"
        badge_txt = "失败" if failed else "成功"
        head_bits = [
            f'<span class="srn-badge {badge_cls}">{badge_txt}</span>',
            f'<span class="srn-title">{_esc(sub_name)}</span>',
            f'<span class="srn-badge srn-badge-info">共 {total_items} 条资源</span>',
        ]
        if rounds > 1:
            round_txt = f"第 {rounds} 次更新"
            if last_count > 0:
                round_txt += f" · 本轮 +{last_count}"
            head_bits.append(f'<span class="srn-meta">{_esc(round_txt)}</span>')
        if channels:
            head_bits.append(f'<span class="srn-meta">{_esc(channels)}</span>')
        time_title = _esc(
            f"最近更新：{_fmt_full_time(ts)}"
            + (f"\n首次拦截：{_fmt_full_time(first_ts)}" if first_ts and first_ts < ts else "")
        )
        head_bits.append(f'<span class="srn-meta" title="{time_title}">{_esc(_fmt_short_time(ts))}</span>')
        collapse_top_btn = (
            '<button type="button" class="srn-act srn-act-collapse" '
            'onclick="__srn.toggleItems(this)">收起资源列表</button>'
            if len(items) > _VISIBLE_ITEMS else ""
        )
        head_bits.append(
            '<span class="srn-actions">'
            f'{collapse_top_btn}'
            f'<button type="button" class="srn-act" onclick="__srn.pushOne(this,\'{record_id}\')">重推</button>'
            f'<button type="button" class="srn-act srn-act-del" onclick="__srn.delOne(this,\'{record_id}\')">删除</button>'
            '</span>'
        )

        error_html = (
            f'<div class="srn-err-box">最近推送失败：{_esc(error_msg)}</div>'
            if error_msg else ""
        )

        item_rows: List[str] = []
        for idx, entry in enumerate(items):
            site = str(entry.get("site") or "").strip()
            title = str(entry.get("title") or "").strip()
            reason = str(entry.get("reason") or "")
            last_seen = float(entry.get("last_seen") or ts)
            extra_cls = " srn-item-extra" if idx >= _VISIBLE_ITEMS else ""
            site_html = f'<span class="srn-site">{_esc(site)}</span>' if site else ""
            new_html = '<span class="srn-badge srn-badge-new">新</span>' if entry.get("is_new") else ""
            reason_html = (
                f'<span class="srn-reason" title="{_esc(reason)}">{_esc(_reason_short_label(reason))}</span>'
                if reason else ""
            )
            time_html = (
                f'<span class="srn-item-time">{_esc(_fmt_short_time(last_seen))}</span>'
                if last_seen else ""
            )
            detail = str(entry.get("detail") or "").strip()
            dl_html = (
                f'<button type="button" class="srn-dl" title="打开 MoviePilot 下载确认界面" '
                f'onclick="__srn.download(this,\'{record_id}\',{idx})">下载</button>'
            )
            detail_html = _render_detail_html(detail, tail=dl_html)
            url = self._safe_url(entry.get("url"))
            if url and not self._is_download_link(url):
                title_html = (
                    f'<a class="srn-item-title srn-item-link" href="{_esc(url)}" '
                    f'target="_blank" rel="noopener noreferrer">{_esc(title)}</a>'
                )
            else:
                title_html = (
                    f'<span class="srn-item-title srn-item-link srn-item-resolve" role="link" '
                    f'title="点击解析并打开种子详情页" '
                    f'onclick="__srn.openDetail(this,\'{record_id}\',{idx})">{_esc(title)}</span>'
                )
            right_html = (
                '<span class="srn-item-right">'
                f'<span class="srn-item-top">{reason_html}{time_html}</span>'
                '</span>'
            )
            item_rows.append(
                f'<div class="srn-item{extra_cls}">'
                f'{site_html}{new_html}'
                f'{title_html}{right_html}'
                f'{detail_html}'
                '</div>'
            )

        items_html = f'<div class="srn-items">{"".join(item_rows)}</div>' if item_rows else ""
        more_btn = ""
        if len(items) > _VISIBLE_ITEMS:
            more_label = f"展开其余 {len(items) - _VISIBLE_ITEMS} 条资源"
            more_btn = (
                f'<button type="button" class="srn-more-items" '
                f'data-more-label="{_esc(more_label)}" '
                'onclick="__srn.toggleItems(this)">'
                f'{_esc(more_label)}</button>'
            )

        foot_html = ""
        if not item_rows and item.get("text"):
            foot_html = f'<div class="srn-foot">{_esc(item.get("text"))}</div>'
        elif rounds > 1 and first_ts and first_ts < ts:
            foot_html = f'<div class="srn-foot">首次拦截 {_esc(_fmt_short_time(first_ts))}，后续同订阅拦截已自动合并更新</div>'

        return (
            f'<div class="srn-row" data-id="{record_id}" data-status="{status_key}" '
            f'data-time="{ts}" data-count="{total_items}" data-search="{search_attr}">'
            '<div class="srn-card-layout">'
            f'<div class="srn-poster-wrap" role="button" tabindex="0" aria-pressed="false" '
            'aria-label="点击海报选中或取消选中" title="点击海报选中" '
            f'onclick="__srn.toggle(this,\'{record_id}\')" '
            f'onkeydown="if(event.key===\'Enter\'||event.key===\' \'){{event.preventDefault();__srn.toggle(this,\'{record_id}\');}}">'
            f'{poster_html}</div>'
            '<div class="srn-body">'
            f'<div class="srn-head">{"".join(head_bits)}</div>'
            f'{error_html}'
            f'{items_html}'
            f'{more_btn}'
            f'{foot_html}'
            '</div>'
            '</div>'
            '</div>'
        )

    def get_page(self) -> List[dict]:
        """渲染详情页：按订阅合并展示拦截记录，支持筛选、搜索、分页、重推与删除。"""
        history = sorted(
            self._ensure_history_ids(reconcile=True),
            key=lambda item: float(item.get("time") or 0),
            reverse=True,
        )
        total = len(history)
        success = sum(1 for item in history if item.get("status") == "success")
        failed_count = total - success
        total_items = sum(
            len(_record_items(item)) or int(item.get("count") or 0)
            for item in history
        )
        latest = _fmt_short_time(history[0]["time"]) if history else "暂无"
        latest_full = _fmt_full_time(history[0]["time"]) if history else ""

        missing_webhook = "wecom_bot" in self._normalize_channels(self._channels) and not self._wecom_webhook
        warn_block: List[Dict[str, Any]] = []
        if missing_webhook:
            warn_block.append({
                "component": "VAlert",
                "props": {
                    "type": "warning",
                    "variant": "tonal",
                    "density": "compact",
                    "class": "mb-3",
                    "text": "已勾选「企微群机器人」但未填写 Webhook 地址，该渠道推送会被跳过。请前往插件设置补充地址。",
                },
            })

        state_pill_cls = "srn-pill srn-pill-ok" if self._enabled else "srn-pill srn-pill-warn"
        state_pill_txt = "运行中" if self._enabled else "未启用"
        channel_txt = self._channel_labels(self._normalize_channels(self._channels))
        fail_cls = "srn-kpi-val srn-kpi-err" if failed_count else "srn-kpi-val"

        hide = ' style="display:none"'
        vis_style = "" if history else hide
        empty_style = hide if history else ' style="display:block"'
        empty_title = "暂无拦截记录"
        empty_sub = (
            "插件当前处于运行中：当订阅搜索命中资源但被规则拦截时，这里会按订阅合并显示。"
            if self._enabled
            else "插件尚未启用，请先在插件设置中打开开关并选择通知渠道。"
        )

        try:
            self._backfill_page_urls(history)
        except Exception as error:
            logger.warning(f"{self.LOG_TAG}回填种子详情页地址失败：{error}")
        cards_html = "".join(self._render_card_html(item) for item in history)
        page_html = (
            f"<style>{_PAGE_CSS}</style>"
            '<div class="srn-stat-card">'
            '<div class="srn-stat-grid">'
            f'<div class="srn-kpi"><div class="srn-kpi-lbl">订阅卡片</div><div class="srn-kpi-val" id="srn-stat-total">{total}</div></div>'
            f'<div class="srn-kpi"><div class="srn-kpi-lbl">累计拦截</div><div class="srn-kpi-val" id="srn-stat-items">{total_items}</div></div>'
            f'<div class="srn-kpi"><div class="srn-kpi-lbl">推送失败</div><div class="{fail_cls}" id="srn-stat-fail">{failed_count}</div></div>'
            f'<div class="srn-kpi"><div class="srn-kpi-lbl">最近更新</div><div class="srn-kpi-val srn-kpi-time" id="srn-stat-latest" title="{_esc(latest_full)}">{_esc(latest)}</div></div>'
            '<div class="srn-meta-pills">'
            f'<span class="{state_pill_cls}">{state_pill_txt}</span>'
            f'<span class="srn-pill">{_esc(channel_txt)}</span>'
            f'<span class="srn-pill">去重 {self._dedupe_days} 天</span>'
            f'<span class="srn-pill">保留 {self._history_days} 天</span>'
            '</div>'
            '</div>'
            '</div>'
            f'<div class="srn-filter-bar" id="srn-filter-bar"{vis_style}>'
            '<div class="srn-seg">'
            f'<button type="button" id="srn-flt-all" class="srn-flt active" onclick="__srn.setFilter(\'all\',this)">全部 ({total})</button>'
            f'<button type="button" id="srn-flt-ok" class="srn-flt" onclick="__srn.setFilter(\'success\',this)">成功 ({success})</button>'
            f'<button type="button" id="srn-flt-fail" class="srn-flt" onclick="__srn.setFilter(\'failed\',this)">失败 ({failed_count})</button>'
            '</div>'
            '<input type="search" id="srn-search" class="srn-search" placeholder="搜索订阅名、站点或种子关键词…" oninput="__srn.onSearch(this)">'
            '<button type="button" class="srn-btn-help" onclick="__srn.toggleHelp()">? 说明</button>'
            '</div>'
            '<div class="srn-help" id="srn-help">'
            '同一订阅的多次拦截已自动合并为一张卡片，新增资源原地追加并标记「新」。点击卡片海报即可选中或取消选中；点击资源名称打开 PT 站种子详情页（旧记录会按需重新解析），点击「优先级」下方「下载」按钮弹出下载确认界面，可选择下载器与保存目录后再提交。'
            '「重推 / 推送选中」会按当前渠道重新发送最近一轮通知（不新增记录、不动去重缓存）；'
            '「删除 / 删除选中」会同步清除该卡片下所有关联资源的去重缓存，之后可再次提醒；'
            '「全部清除」将清空所有记录与缓存。'
            '</div>'
            f'<div class="srn-bar" id="srn-bar"{vis_style}>'
            '<label class="srn-all">'
            '<input type="checkbox" id="srn-all" class="srn-cb" onclick="__srn.all(this)">'
            '<span>全选</span></label>'
            '<span class="srn-count" id="srn-count">未选择</span>'
            '<span class="srn-gap"></span>'
            '<button type="button" id="srn-push" class="srn-btn srn-btn-push" disabled onclick="__srn.push(this)"><span class="srn-txt">推送选中</span></button>'
            '<button type="button" id="srn-delete" class="srn-btn srn-btn-del" disabled onclick="__srn.del(this)"><span class="srn-txt">删除选中</span></button>'
            '<button type="button" id="srn-clear" class="srn-btn srn-btn-ghost" onclick="__srn.clearAll(this)">全部清除</button>'
            '</div>'
            '<div class="srn-toast" id="srn-toast">'
            '<span id="srn-toast-msg"></span>'
            '<button type="button" class="srn-toast-close" onclick="__srn.hideToast()">×</button>'
            '</div>'
            f'<div id="srn-list">{cards_html}</div>'
            '<button type="button" id="srn-load-more" class="srn-load-more" onclick="__srn.loadMore()"></button>'
            f'<div class="srn-empty" id="srn-empty" data-orig-title="{_esc(empty_title)}" data-orig-sub="{_esc(empty_sub)}"{empty_style}>'
            f'<div class="srn-empty-title" id="srn-empty-title">{_esc(empty_title)}</div>'
            f'<div class="srn-empty-sub" id="srn-empty-sub">{_esc(empty_sub)}</div>'
            '</div>'
            '<div class="srn-mask" id="srn-dl-mask" onclick="if(event.target===this)__srn.closeDlDialog()">'
            '<div class="srn-dlg" role="dialog" aria-modal="true" aria-label="确认下载">'
            '<div class="srn-dlg-head">'
            '<span aria-hidden="true">⇩</span>'
            '<div><div class="srn-dlg-title">确认下载</div>'
            '<div class="srn-dlg-sub" id="srn-dlg-sub"></div></div>'
            '<button type="button" class="srn-dlg-x" aria-label="关闭" onclick="__srn.closeDlDialog()">×</button>'
            '</div>'
            '<div class="srn-dlg-body">'
            '<div class="srn-dlg-row"><span class="srn-dlg-ico" aria-hidden="true">◎</span>'
            '<div class="srn-dlg-main"><span class="srn-dlg-name" id="srn-dlg-name"></span>'
            '<span class="srn-dlg-seed" id="srn-dlg-seed"></span>'
            '<span class="srn-dlg-peer" id="srn-dlg-peer"></span></div></div>'
            '<div class="srn-dlg-row" id="srn-dlg-desc-row"><span class="srn-dlg-ico" aria-hidden="true">≡</span>'
            '<div class="srn-dlg-main"><span class="srn-dlg-desc" id="srn-dlg-desc"></span></div></div>'
            '<div class="srn-dlg-row"><span class="srn-dlg-ico" aria-hidden="true">▤</span>'
            '<div class="srn-dlg-main"><span class="srn-dlg-size" id="srn-dlg-size"></span></div></div>'
            '</div>'
            '<div class="srn-dlg-fields">'
            '<div class="srn-dlg-field"><span class="srn-dlg-lbl">下载器</span>'
            '<select class="srn-dlg-sel" id="srn-dlg-downloader"><option value="">留空默认</option></select></div>'
            '<div class="srn-dlg-field"><span class="srn-dlg-lbl">保存目录</span>'
            '<input type="text" class="srn-dlg-sel srn-dlg-path-input" id="srn-dlg-path" '
            'list="srn-dlg-path-list" placeholder="留空自动匹配" autocomplete="off">'
            '<datalist id="srn-dlg-path-list"></datalist></div>'
            '</div>'
            '<button type="button" class="srn-dlg-adv-toggle" id="srn-dlg-adv-btn" '
            'onclick="__srn.toggleAdv(this)">显示高级选项</button>'
            '<div class="srn-dlg-adv" id="srn-dlg-adv">'
            '<div class="srn-dlg-field"><span class="srn-dlg-lbl">说明</span>'
            '<span class="srn-dlg-desc">确认后将按 MoviePilot 当前权限与站点凭据提交下载任务；'
            '如无法识别媒体信息，会再次询问是否继续下载。</span></div></div>'
            '<div class="srn-dlg-foot">'
            '<button type="button" class="srn-dlg-cancel" onclick="__srn.closeDlDialog()">取消</button>'
            '<button type="button" class="srn-dlg-ok" id="srn-dlg-ok" onclick="__srn.dlSubmit()">开始下载</button>'
            '</div>'
            '</div>'
            '</div>'
        )

        # 用加载失败占位图触发 onerror 初始化或重置状态（解决 SPA 路由切换后状态残留）
        boot_block = {
            "component": "div",
            "html": (
                '<img src="srn-boot.png" alt="" style="display:none" '
                f'onerror="if(window.__srn){{window.__srn.init()}}else{{window.__srn={_escape_attr(_PAGE_JS)}}}">'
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
                            *warn_block,
                            boot_block,
                            {"component": "div", "html": page_html},
                        ],
                    }
                ],
            }
        ]

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        selected = self._normalize_channels(self._channels)
        missing_webhook = "wecom_bot" in selected and not self._wecom_webhook
        warn_rows: List[Dict[str, Any]] = []
        if missing_webhook:
            warn_rows.append({
                "component": "VAlert",
                "props": {
                    "type": "warning",
                    "variant": "tonal",
                    "density": "compact",
                    "class": "mb-3",
                    "text": "当前已勾选「企微群机器人（Webhook）」，但尚未填写 Webhook 地址，该渠道会被跳过。",
                },
            })

        return [
            {
                "component": "VForm",
                "content": [
                    *warn_rows,
                    {
                        "component": "VCard",
                        "props": {"variant": "tonal", "rounded": "lg", "class": "mb-3"},
                        "content": [
                            {
                                "component": "VCardText",
                                "props": {"class": "pa-4"},
                                "content": [
                                    {
                                        "component": "div",
                                        "props": {"class": "text-subtitle-2 mb-3 font-weight-bold"},
                                        "text": "基础开关与通知渠道",
                                    },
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
                                                        "component": "VSelect",
                                                        "props": {
                                                            "multiple": True,
                                                            "chips": True,
                                                            "model": "channels",
                                                            "label": "通知渠道（可多选）",
                                                            "hint": "勾选「所有已启用渠道」时会替代 QQ 与企业微信应用；「企微群机器人」不包含在内，需单独勾选并填写下方地址",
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
                                                        "component": "VTextField",
                                                        "props": {
                                                            "model": "wecom_webhook",
                                                            "label": "企微群机器人 Webhook 地址",
                                                            "placeholder": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxxxxxxx",
                                                            "clearable": True,
                                                            "prepend-inner-icon": "mdi-link-variant",
                                                            "hint": "企业微信群 → 右上角设置 → 群机器人 → 添加机器人 → 复制 Webhook 地址（不校验出口 IP，动态公网 IP 可直接用）",
                                                            "persistent-hint": True,
                                                        },
                                                    }
                                                ],
                                            }
                                        ],
                                    },
                                ],
                            }
                        ],
                    },
                    {
                        "component": "VCard",
                        "props": {"variant": "tonal", "rounded": "lg", "class": "mb-3"},
                        "content": [
                            {
                                "component": "VCardText",
                                "props": {"class": "pa-4"},
                                "content": [
                                    {
                                        "component": "div",
                                        "props": {"class": "text-subtitle-2 mb-3 font-weight-bold"},
                                        "text": "拦截与提醒规则",
                                    },
                                    {
                                        "component": "VRow",
                                        "content": [
                                            {
                                                "component": "VCol",
                                                "props": {"cols": 12, "md": 5},
                                                "content": [
                                                    {
                                                        "component": "VSwitch",
                                                        "props": {
                                                            "model": "only_when_none_passed",
                                                            "label": "仅全部未通过时提醒",
                                                            "hint": "本轮有资源成功通过规则并进入下载时不提醒",
                                                            "persistent-hint": True,
                                                        },
                                                    },
                                                    {
                                                        "component": "VSwitch",
                                                        "props": {
                                                            "model": "auto_clear_on_download",
                                                            "label": "命中下载后自动清除记录",
                                                            "hint": "订阅命中下载、完成入库或被移除后，自动删除该订阅的拦截提醒记录",
                                                            "persistent-hint": True,
                                                            "class": "mt-2",
                                                        },
                                                    },
                                                ],
                                            },
                                            {
                                                "component": "VCol",
                                                "props": {"cols": 12, "md": 7},
                                                "content": [
                                                    {
                                                        "component": "VSelect",
                                                        "props": {
                                                            "multiple": True,
                                                            "chips": True,
                                                            "clearable": True,
                                                            "model": "notify_scope",
                                                            "label": "提醒的拦截原因",
                                                            "hint": "「洗版/升级范围」默认关闭，避免洗版订阅因优先级未达标反复提醒",
                                                            "persistent-hint": True,
                                                            "items": [
                                                                {"title": "优先级过滤规则", "value": "rule"},
                                                                {"title": "订阅筛选条件", "value": "filter"},
                                                                {"title": "洗版/升级范围", "value": "best_version"},
                                                            ],
                                                        },
                                                    }
                                                ],
                                            },
                                        ],
                                    },
                                    {
                                        "component": "VRow",
                                        "props": {"class": "mt-2"},
                                        "content": [
                                            {
                                                "component": "VCol",
                                                "props": {"cols": 12, "md": 5},
                                                "content": [
                                                    {
                                                        "component": "VSwitch",
                                                        "props": {
                                                            "model": "auto_unsubscribe_on_imported",
                                                            "label": "资源入库后自动取消订阅",
                                                            "hint": "默认关闭；开启后剧集全部集数入库（缺失集数=0，含洗版订阅）将在详情页或定时对账时自动删除该订阅",
                                                            "persistent-hint": True,
                                                        },
                                                    },
                                                ],
                                            },
                                            {
                                                "component": "VCol",
                                                "props": {"cols": 12, "md": 7},
                                                "content": [
                                                    {
                                                        "component": "VTextField",
                                                        "props": {
                                                            "model": "reconcile_cron",
                                                            "label": "入库对账定时 Cron",
                                                            "placeholder": "0 */6 * * *",
                                                            "hint": "5 段 Cron 表达式，默认每 6 小时整点执行一次；保存后按此表达式定时对账",
                                                            "persistent-hint": True,
                                                        },
                                                    },
                                                ],
                                            },
                                        ],
                                    },
                                ],
                            }
                        ],
                    },
                    {
                        "component": "VCard",
                        "props": {"variant": "tonal", "rounded": "lg", "class": "mb-3"},
                        "content": [
                            {
                                "component": "VCardText",
                                "props": {"class": "pa-4"},
                                "content": [
                                    {
                                        "component": "div",
                                        "props": {"class": "text-subtitle-2 mb-3 font-weight-bold"},
                                        "text": "频率与记录管理",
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
                                                            "type": "number",
                                                            "min": 1,
                                                            "max": 365,
                                                            "suffix": "天",
                                                            "label": "同一资源去重天数",
                                                            "placeholder": "30",
                                                            "hint": "范围 1–365 天",
                                                            "persistent-hint": True,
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
                                                            "type": "number",
                                                            "min": 1,
                                                            "max": 50,
                                                            "suffix": "条",
                                                            "label": "单条通知最多列出资源数",
                                                            "placeholder": "10",
                                                            "hint": "范围 1–50 条",
                                                            "persistent-hint": True,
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
                                                            "type": "number",
                                                            "min": 1,
                                                            "max": 365,
                                                            "suffix": "天",
                                                            "label": "详情页记录保存天数",
                                                            "placeholder": "30",
                                                            "hint": "超期自动清理（范围 1–365 天）",
                                                            "persistent-hint": True,
                                                        },
                                                    }
                                                ],
                                            },
                                        ],
                                    },
                                ],
                            }
                        ],
                    },
                    {
                        "component": "VAlert",
                        "props": {
                            "type": "info",
                            "variant": "tonal",
                            "density": "compact",
                            "text": "仅在订阅自动搜索时判断拦截；同一订阅的多次拦截在详情页合并为一张卡片并更新明细，勾选删除会同步回收对应资源的去重缓存。",
                        },
                    },
                ],
            }
        ], {
            "enabled": False,
            "channels": ["qq"],
            "wecom_webhook": "",
            "only_when_none_passed": True,
            "auto_clear_on_download": True,
            "auto_unsubscribe_on_imported": False,
            "reconcile_cron": DEFAULT_RECONCILE_CRON,
            "notify_scope": ["rule", "filter"],
            "dedupe_days": "30",
            "max_items": "10",
            "history_days": "30",
        }
