import threading
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Dict, Any, Optional, Tuple, List

from fastapi import Query

from app import schemas
from app.chain.media import MediaChain
from app.chain.download import DownloadChain
from app.chain.subscribe import SubscribeChain
from app.sdk.network import RequestUtils
from app.sdk.config import settings
from app.sdk.events import eventmanager, Event
from app.sdk.media import MetaInfo
from app.plugins import _PluginBase
from app.plugins.doubanwatchlog.DoubanHelper import DoubanHelper
from app.schemas import WebhookEventInfo, MediaInfo
from app.schemas.types import EventType, MediaSource, MediaType, NotificationType
import re
from app.sdk.logging import logger
from apscheduler.triggers.cron import CronTrigger

lock = threading.Lock()
wishlist_lock = threading.Lock()

# 豆瓣想看定时同步默认 Cron：每 6 小时整点执行一次
DEFAULT_WISHLIST_CRON = "0 */6 * * *"

# 视为“开始播放”的事件，剧集第 2 集起“起播即在看”
PLAY_START = {"playback.start", "media.play", "PlaybackStart"}
# 视为“播放停止”的事件，Jellyfin 靠它算进度
PLAY_STOP = {"playback.stop", "PlaybackStop"}
# 进度类事件：Jellyfin 的 PlaybackProgress、Emby 的暂停/继续
PLAY_PROGRESS = {"playback.progress", "PlaybackProgress", "playback.pause", "playback.unpause"}
# 视为“已标记为已播放”的事件，Emby 勾选该通知后下发
MARK_PLAYED = {"item.markplayed", "media.scrobble"}
# 档案记录结构版本：v1 无 status/rating，v2 起统一记录状态与评分
DATA_VERSION = 2


class DouBanWatchLog(_PluginBase):
    # 插件名称
    plugin_name = "豆瓣观影记录同步"
    # 插件描述
    plugin_desc = "按进度同步豆瓣：剧集第 1 集达到阈值、第 2 集起起播记「在看」，最后一集达到阈值记「看过」；电影达到最小观看时长（默认 30 分钟）记「在看」，达到阈值记「看过」。已看过的条目二刷不降级。插件页按月归档，支持点星打分与手动标记看过。"
    # 插件图标
    plugin_icon = "douban.png"
    # 插件版本
    plugin_version = "1.2.1"
    # 插件作者
    plugin_author = "BigRiceFrog"
    # 作者主页
    author_url = "https://github.com/BigRiceFrog"
    # 插件配置项ID前缀
    plugin_config_prefix = "doubanwatchlog_"
    # 加载顺序
    plugin_order = 15
    # 可使用的用户级别
    auth_level = 1

    _enable = False
    _private = True
    _first = True
    _user = ""
    _exclude = ""
    _cookie = ""
    _threshold = 80.0
    _movie_watch_min_minutes = 30
    _wishlist_enabled = False
    _wishlist_users = ""
    _wishlist_days = 7
    _wishlist_onlyonce = False
    _wishlist_cron = DEFAULT_WISHLIST_CRON
    _wishlist_timer = None

    _pc_month = None
    _pc_num = None
    _mobile_month = None
    _mobile_num = None

    _wait_process: Dict = None

    def init_plugin(self, config: dict = None):
        self.stop_service()
        config = config or {}
        self._enable = config.get("enable", False)
        self._private = config.get("private", True)
        self._first = config.get("first", True)
        self._user = config.get("user", "")
        self._exclude = config.get("exclude", "")
        self._cookie = config.get("cookie", "")
        self._wishlist_enabled = config.get("wishlist_enabled", False)
        self._wishlist_users = config.get("wishlist_users", "")
        try:
            self._wishlist_days = max(1, min(90, int(config.get("wishlist_days") or 7)))
        except (TypeError, ValueError):
            self._wishlist_days = 7
        self._wishlist_onlyonce = config.get("wishlist_onlyonce", False)
        self._wishlist_cron = self._normalize_wishlist_cron(config.get("wishlist_cron"))
        self._media_chain = MediaChain()
        self.downloadchain = DownloadChain()
        self.subscribechain = SubscribeChain()

        self._threshold = float(config.get("threshold") or 80)
        try:
            raw_minutes = config.get("movie_watch_min_minutes")
            self._movie_watch_min_minutes = max(
                0, min(600, int(raw_minutes if raw_minutes is not None else 30))
            )
        except (TypeError, ValueError):
            self._movie_watch_min_minutes = 30

        self._pc_month = int(config.get("pc_month")) if config.get("pc_month", None) else 3
        self._pc_num = int(config.get("pc_num", 50)) if config.get("pc_num", None) else 50
        self._mobile_month = int(config.get("mobile_month")) if config.get("mobile_month", None) else 2
        self._mobile_num = int(config.get("mobile_num")) if config.get("mobile_num", None) else 15

        if self.get_data("processed"):
            from app.db.plugindata_oper import PluginDataOper
            PluginDataOper().del_data(plugin_id="DouBanWatchLog")
            logger.warn("检测到本插件旧版本数据，删除旧版本数据，避免报错...")

        # 记录结构升级：v1 的条目没有 status/rating，无法区分在看/看过与是否已打分。
        # 按 v2 一次性清空重建，只保留今后新产生的记录（豆瓣上已有的数据不受影响）。
        if self.get_data("data_version") != DATA_VERSION:
            self.save_data("data", {})
            self.save_data("wait", {})
            self.save_data("data_version", DATA_VERSION)
            logger.info("豆瓣档案记录结构升级到 v2，本地历史记录已清空，豆瓣数据不受影响")

        if self._wishlist_onlyonce:
            self._wishlist_onlyonce = False
            updated = dict(config)
            updated["wishlist_onlyonce"] = False
            self.update_config(updated)
            if self._enable and self._wishlist_users.strip():
                self._wishlist_timer = threading.Timer(3, self.sync_wishlist)
                self._wishlist_timer.daemon = True
                self._wishlist_timer.start()

    @eventmanager.register(EventType.WebhookMessage)
    def sync_log(self, event: Event):
        """
        按播放事件同步豆瓣状态：

        - 剧集：第 1 集进度达到阈值记「在看」；第 2 集起起播即记「在看」；最后一集达到阈值记「看过」
        - 电影：起播即记「在看」，达到阈值或标记已播放记「看过」
        - 已经「看过」的条目继续观看（二刷三刷）不再降级为「在看」
        """
        if not self._enable:
            return

        event_info: WebhookEventInfo = event.event_data
        if not event_info:
            return

        users = [item.strip() for item in (self._user or "").split(",") if item.strip()]
        if users and event_info.user_name not in users:
            return

        event_name = event_info.event or ""
        processed_items: Dict = self.get_data('data') or {}
        self._wait_process: Dict = self.get_data('wait') or {}

        exclude_result = self.exclude_keyword(path=event_info.item_path, keywords=self._exclude)
        if not exclude_result.get("ret", False):
            logger.info(exclude_result.get("message", ""))
            return

        if event_name in PLAY_START:
            self._handle_play_start(event_info, processed_items)
            return

        if self._is_finished(event_info):
            logger.info(" ")
            logger.info(f"已看完 {event_info.item_name}（{self._finish_reason(event_info)}）")
            if event_info.item_type == "TV":
                self._process_tv_show(event_info, processed_items)
            elif event_info.item_type == "MOV":
                self._process_movie(event_info, processed_items)
            return

        # 未看完的播放事件：带进度（或剧集起播）时按「在看」规则处理
        if event_name in PLAY_STOP or event_name in PLAY_PROGRESS or event_info.percentage is not None:
            self._handle_in_progress(event_info, processed_items)
            if event_name in PLAY_STOP or event_name == "UserDataSaved":
                logger.info(
                    f"{event_info.item_name} {self._finish_reason(event_info)}，"
                    f"未达到看完阈值 {int(self._threshold)}%"
                )

    @staticmethod
    def _existing_status(processed_items: Dict, title: str) -> Optional[str]:
        """读取条目记录里的状态；缺 status 的旧记录按是否有评分推断。"""
        existing = processed_items.get(title)
        if not isinstance(existing, dict):
            return None
        return existing.get("status") or ("collect" if existing.get("rating") else "do")

    def _skip_sync(self, processed_items: Dict, title: str, status: str, quiet: bool = False) -> bool:
        """
        判断本次同步是否应跳过：

        - 状态没变化不重复请求豆瓣
        - 已「看过」的条目不降级回「在看」（二刷/三刷）
        """
        current = self._existing_status(processed_items, title)
        if current == status:
            if not quiet:
                logger.info(f"{title} 已是豆瓣{'看过' if status == 'collect' else '在看'}，不处理")
            return True
        if current == "collect" and status == "do":
            if quiet:
                logger.debug(f"{title} 已标记为看过，忽略本次「在看」（二刷不降级）")
            else:
                logger.info(f"{title} 已标记为看过，忽略本次「在看」（二刷不降级）")
            return True
        return False

    def _handle_play_start(self, event_info: WebhookEventInfo, processed_items: Dict):
        """开始播放：剧集第 2 集起直接记「在看」，第 1 集等进度达标；电影起播即记「在看」。"""
        if event_info.item_type == "TV":
            identity = self._resolve_series_identity(event_info)
            if not identity:
                return
            title, season_id, episode_id = identity
            if episode_id <= 1:
                logger.info(f"开始播放 {event_info.item_name}，第1集需进度达到 {int(self._threshold)}% 才记在看")
                return
            self._apply_tv_status(title, season_id, episode_id, "do", "起播即标记为在看",
                                  event_info, processed_items, quiet=True)
        elif event_info.item_type == "MOV":
            if not self._movie_can_mark_watching(event_info):
                logger.info(
                    f"开始播放 {event_info.item_name}，已播放 "
                    f"{self._movie_played_minutes(event_info)} 分钟，"
                    f"未达到在看门槛 {self._movie_watch_min_minutes} 分钟，暂不标记在看"
                )
                return
            self._apply_movie_status(event_info.item_name, "do", "达到最小观看时长，标记为在看",
                                     event_info, processed_items, quiet=True)

    def _handle_in_progress(self, event_info: WebhookEventInfo, processed_items: Dict):
        """未看完的播放事件：按进度判断是否记「在看」或「看过」。"""
        if event_info.item_type == "TV":
            if event_info.percentage is None:
                # 没有进度字段的起播类事件，按起播规则处理
                self._handle_play_start(event_info, processed_items)
                return
            self._handle_tv_progress(event_info, processed_items, float(event_info.percentage))
        elif event_info.item_type == "MOV":
            self._handle_movie_progress(event_info, processed_items)

    def _handle_tv_progress(self, event_info: WebhookEventInfo, processed_items: Dict, percentage: float):
        identity = self._resolve_series_identity(event_info)
        if not identity:
            return
        title, season_id, episode_id = identity
        if episode_id <= 1 and not self._first:
            return
        key = self.format_title(title, season_id)
        if self._existing_status(processed_items, key) == "collect":
            logger.debug(f"{key} 已标记为看过，忽略本次进度事件（二刷不降级）")
            return

        if episode_id <= 1:
            # 第 1 集：达到阈值才记在看
            if percentage >= self._threshold:
                self._apply_tv_status(title, season_id, episode_id, "do",
                                      f"第1集进度 {round(percentage, 1)}% 达到阈值，标记为在看",
                                      event_info, processed_items, quiet=True)
            return

        if percentage < self._threshold:
            # 第 2 集起：只要在播就记在看
            self._apply_tv_status(title, season_id, episode_id, "do",
                                  f"第{episode_id}集观看中，标记为在看",
                                  event_info, processed_items, quiet=True)
            return

        # 第 2 集起且进度达标：最后一集记看过，其余仍是在看
        mediainfo = self._resolve_tv_media(title, season_id, event_info)
        episodes = (mediainfo.seasons.get(season_id, []) if mediainfo else []) or []
        total = len(episodes)
        if total and episode_id >= total:
            self._apply_tv_status(title, season_id, episode_id, "collect",
                                  f"最后一集（共{total}集）进度 {round(percentage, 1)}% 达到阈值，标记为看过",
                                  event_info, processed_items, mediainfo=mediainfo)
        else:
            self._apply_tv_status(title, season_id, episode_id, "do",
                                  f"第{episode_id}集达到阈值，标记为在看",
                                  event_info, processed_items, quiet=True, mediainfo=mediainfo)

    def _handle_movie_progress(self, event_info: WebhookEventInfo, processed_items: Dict):
        """电影播放中：未标记时记「在看」，进度达到阈值记「看过」；已看过不降级。"""
        title = event_info.item_name
        current = self._existing_status(processed_items, title)
        if current == "collect":
            # 已看过不降级
            return

        percentage = event_info.percentage
        if percentage is not None and float(percentage) >= self._threshold:
            self._apply_movie_status(
                title, "collect",
                f"进度 {round(float(percentage), 1)}% 达到阈值，标记为看过",
                event_info, processed_items,
            )
            return

        if current == "do":
            return
        if not self._movie_can_mark_watching(event_info):
            logger.info(
                f"{title} 已播放 {self._movie_played_minutes(event_info)} 分钟，"
                f"未达到在看门槛 {self._movie_watch_min_minutes} 分钟，暂不标记在看"
            )
            return
        self._apply_movie_status(title, "do", "达到最小观看时长，标记为在看",
                                 event_info, processed_items, quiet=True)

    @staticmethod
    def _movie_played_minutes(event_info: WebhookEventInfo) -> Optional[float]:
        """
        从 Webhook 原始报文读取电影已播放分钟数。

        Jellyfin：PlaybackPositionTicks / RunTimeTicks（顶层）；
        Emby：PlaybackInfo.PositionTicks / Item.RunTimeTicks。
        1 tick = 100ns，即 1/10^7 秒。拿不到时返回 None。
        """
        raw = event_info.json_object or {}
        item = raw.get("Item") if isinstance(raw.get("Item"), dict) else {}
        playback_info = raw.get("PlaybackInfo") if isinstance(raw.get("PlaybackInfo"), dict) else {}
        position = None
        for value in (raw.get("PlaybackPositionTicks"),
                      playback_info.get("PositionTicks"),
                      item.get("PlaybackPositionTicks")):
            if isinstance(value, (int, float)) and value >= 0:
                position = float(value)
                break
        runtime = raw.get("RunTimeTicks") or item.get("RunTimeTicks")
        if position is None and isinstance(runtime, (int, float)) and runtime > 0 and event_info.percentage is not None:
            position = float(runtime) * float(event_info.percentage) / 100.0
        if position is None:
            return None
        return position / 10_000_000.0 / 60.0

    def _movie_can_mark_watching(self, event_info: WebhookEventInfo) -> bool:
        """电影标记「在看」的最小观看时长门槛；0 表示不限制，拿不到时长时不拦截。"""
        limit = self._movie_watch_min_minutes
        if not limit or limit <= 0:
            return True
        minutes = self._movie_played_minutes(event_info)
        return minutes is None or minutes >= limit

    def _apply_movie_status(self, title: str, status: str, action: str,
                            event_info: WebhookEventInfo, processed_items: Dict,
                            quiet: bool = False):
        """同步电影状态到豆瓣，供起播/进度/看完三条路径复用。"""
        if self._skip_sync(processed_items, title, status, quiet=quiet):
            return
        mediainfo = self._resolve_movie_media(title, event_info)
        if not mediainfo:
            self._retry_pending(processed_items)
            return
        logger.info(f"{title} {action}")
        sync_ret = self._sync_to_douban(title, status, event_info.item_type, processed_items, mediainfo.poster_path)
        if sync_ret is not None:
            self._retry_pending(processed_items, exclude=title)

    def _is_finished(self, event_info: WebhookEventInfo) -> bool:
        """
        判断当前事件是否代表该条目已被看完。
        """
        event_name = event_info.event or ""

        # Emby：已标记为已播放 / 播放达标
        if event_name in MARK_PLAYED:
            return True

        # Jellyfin：播放停止，且进度达标或已完整播放
        if event_name in PLAY_STOP:
            raw = event_info.json_object or {}
            if raw.get("PlayedToCompletion") is True:
                return True
            return float(event_info.percentage or 0) >= self._threshold

        # Jellyfin：手动「标记为已播放」通过 UserDataSaved + TogglePlayed 下发
        if event_name == "UserDataSaved" and event_info.save_reason == "TogglePlayed":
            return True

        return False

    def _finish_reason(self, event_info: WebhookEventInfo) -> str:
        """
        生成完成原因的日志文案，便于排查触发来源。
        """
        event_name = event_info.event or ""
        if event_name in MARK_PLAYED:
            return "标记为已播放"
        if event_name == "UserDataSaved":
            return "手动标记已播放"
        if (event_info.json_object or {}).get("PlayedToCompletion") is True:
            return "已完整播放"
        return f"播放进度 {round(float(event_info.percentage or 0), 1)}%"

    def _resolve_series_identity(self, event_info: WebhookEventInfo):
        """
        解析剧集标题与季集号。

        优先读取媒体服务器直接给出的 SeriesName / 季集号（moviepilot 已拼进 item_name，
        原始报文里也有），只有在缺失时才回退到 item_name 的 " S" 切分，
        避免媒体命名不规范（如「某某 第一季 第一集」）导致解析失败。
        """
        raw = event_info.json_object or {}
        item = raw.get("Item") if isinstance(raw.get("Item"), dict) else {}
        title = raw.get("SeriesName") or item.get("SeriesName")
        season_id = event_info.season_id if event_info.season_id is not None else item.get("ParentIndexNumber")
        episode_id = event_info.episode_id if event_info.episode_id is not None else item.get("IndexNumber")

        name = event_info.item_name or ""
        if not title:
            try:
                title = name[:name.index(" S")]
            except ValueError:
                logger.warn(f"无法解析季集信息，跳过：{name or event_info.item_id}")
                return None

        try:
            title = str(title).strip()
            season_id = int(season_id)
            episode_id = int(episode_id)
        except (TypeError, ValueError):
            logger.warn(f"缺少季集号，跳过：{title or name}")
            return None

        if not title:
            return None
        return title, season_id, episode_id

    @staticmethod
    def _event_item(event_info: WebhookEventInfo) -> Dict:
        """取 Webhook 原始报文里的 Item 对象。"""
        raw = event_info.json_object or {}
        item = raw.get("Item") if isinstance(raw.get("Item"), dict) else {}
        return item

    @staticmethod
    def _series_provider_tmdb_id(event_info: WebhookEventInfo) -> Optional[str]:
        """
        Jellyfin 剧集事件的 Provider_tmdb 是单集 ID，不能当剧集 ID 用；
        SeriesProviderIds.Tmdb 才是剧集级身份。兼容常见模板的扁平写法。
        """
        raw = event_info.json_object or {}
        item = raw.get("Item") if isinstance(raw.get("Item"), dict) else {}
        for scope in (item, raw):
            providers = (scope.get("SeriesProviderIds")
                         or scope.get("seriesProviderIds")
                         or scope.get("series_provider_ids"))
            if isinstance(providers, dict):
                for key in ("Tmdb", "tmdb", "TMDB"):
                    if providers.get(key):
                        return str(providers[key])
            for key in ("SeriesProviderTmdb", "SeriesProvider_tmdb",
                        "SeriesTmdbId", "SeriesTMDBId"):
                if scope.get(key):
                    return str(scope[key])
        return None

    @staticmethod
    def _event_episode_number(event_info: WebhookEventInfo) -> Optional[int]:
        item = DouBanWatchLog._event_item(event_info)
        value = event_info.episode_id if event_info.episode_id is not None else item.get("IndexNumber")
        try:
            return int(value) if value is not None and str(value).isdigit() else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _event_series_year(event_info: WebhookEventInfo) -> Optional[str]:
        """只读剧集级年份，避免用单集制作年份误判母剧。"""
        item = DouBanWatchLog._event_item(event_info)
        for key in ("SeriesPremiereDate", "SeriesProductionYear", "SeriesYear"):
            value = item.get(key)
            if value:
                match = re.search(r"(?:19|20)\d{2}", str(value))
                if match:
                    return match.group(0)
        return None

    def _tv_media_matches(self, mediainfo: Optional[MediaInfo], title: str, season_id: int,
                          episode_id: Optional[int] = None,
                          event_info: Optional[WebhookEventInfo] = None) -> bool:
        """校验识别结果确实是事件里的这部剧这一季，避免同名条目串台。"""
        if not mediainfo or mediainfo.type != MediaType.TV:
            return False
        target = self._normalize_media_name(title)
        if not target:
            return False
        names = [getattr(mediainfo, "title", ""), getattr(mediainfo, "original_title", ""),
                 getattr(mediainfo, "original_name", ""), getattr(mediainfo, "en_title", "")]
        names.extend(getattr(mediainfo, "names", None) or [])
        normalized = [self._normalize_media_name(name) for name in names if name]
        if not any(name == target or (len(name) >= 2 and len(target) >= 2
                                      and (name in target or target in name)) for name in normalized):
            return False
        seasons = getattr(mediainfo, "seasons", {}) or {}
        episodes = seasons.get(season_id) or seasons.get(str(season_id)) or []
        # 例：《信号》第1季第10集曾被识别成只有 8 集的印度剧，这里直接否决
        if episodes and episode_id and episode_id > len(episodes):
            return False
        expected_year = self._event_series_year(event_info) if event_info else None
        if expected_year and mediainfo.year:
            try:
                if abs(int(mediainfo.year) - int(expected_year)) > 1:
                    return False
            except (TypeError, ValueError):
                pass
        return True

    def _search_tv_media_ids(self, title: str, meta: MetaInfo) -> List[str]:
        """按中文标题精确搜索同名剧集，返回可用于精确定位的 TMDB ID。"""
        chain = getattr(self, "_media_chain", None) or MediaChain()
        try:
            results = chain.search_medias(meta=meta, media_source=MediaSource.TMDB) or []
        except Exception as err:
            logger.debug(f"按标题搜索剧集失败 {title}：{err}")
            return []
        compact = self._normalize_media_name(title)
        ids: List[str] = []
        for result in results:
            if self._field(result, "type") != MediaType.TV:
                continue
            names = [self._field(result, field) for field in
                     ("title", "original_title", "original_name", "en_title", "name")]
            names.extend(self._field(result, "names") or [])
            if not any(self._normalize_media_name(name) == compact for name in names if name):
                continue
            media_id = self._field(result, "media_id", "tmdb_id", "id")
            if media_id:
                ids.append(str(media_id))
        return list(dict.fromkeys(ids))

    def _resolve_tv_media(self, title: str, season_id: int, event_info: WebhookEventInfo) -> Optional[MediaInfo]:
        """
        Jellyfin 剧集事件的 Provider_tmdb 指向单集，必须改读 SeriesProviderIds.Tmdb；
        即使拿到剧集 ID 也校验标题/季集数/剧集年份，识别结果不可靠时不返回，
        避免《信号》被同名印度剧顶掉海报。
        """
        tmdb_id = event_info.tmdb_id
        if event_info.channel == "jellyfin":
            tmdb_id = self._series_provider_tmdb_id(event_info)
            if not tmdb_id:
                logger.debug(
                    f"Jellyfin 事件未提供 SeriesProviderIds.Tmdb，忽略单集级 "
                    f"media_id={event_info.media_id}，改用标题精确搜索"
                )

        meta = MetaInfo(title)
        meta.begin_season = season_id
        meta.type = MediaType("电视剧")
        episode_id = self._event_episode_number(event_info)
        mediainfo = None

        if tmdb_id:
            named = self._recognize_media(meta, tmdb_id)
            if named and self._tv_media_matches(named, title, season_id, episode_id, event_info):
                mediainfo = named
            elif named:
                logger.warn(
                    f"事件提供的剧集 TMDB {tmdb_id} 与 {title} 第{season_id}季不匹配"
                    f"（识别为《{named.title}》{named.year}），改用标题精确搜索校正"
                )

        if not mediainfo:
            matched = {}
            for candidate_id in self._search_tv_media_ids(title, meta):
                try:
                    candidate = self._recognize_media(meta, candidate_id)
                except Exception as err:
                    logger.debug(f"标题候选 TMDB {candidate_id} 识别失败：{err}")
                    continue
                if candidate and self._tv_media_matches(candidate, title, season_id, episode_id, event_info):
                    matched[candidate_id] = candidate
            if len(matched) == 1:
                candidate_id, mediainfo = next(iter(matched.items()))
                logger.info(f"{title} 第{season_id}季按标题精确搜索校正为 TMDB {candidate_id}")
            elif len(matched) > 1:
                logger.warn(
                    f"{title} 第{season_id}季标题命中多个同名剧集 {list(matched)}，"
                    f"无法唯一确认，跳过媒体识别以免写错海报"
                )
                return None

        if not mediainfo:
            fallback = self._recognize_media(meta, None)
            if fallback and self._tv_media_matches(fallback, title, season_id, episode_id, event_info):
                mediainfo = fallback
            elif fallback:
                logger.warn(
                    f"{title} 第{season_id}季标题识别结果《{fallback.title}》"
                    f"(TMDB {self._field(fallback, 'media_id', 'tmdb_id')}) 与事件不匹配，已忽略"
                )
            else:
                logger.error('未识别到可靠的媒体信息，请检查 TMDB 网络连接或媒体服务器刮削信息')
        return mediainfo

    def _resolve_movie_media(self, title: str, event_info: WebhookEventInfo) -> Optional[MediaInfo]:
        meta = MetaInfo(title)
        meta.type = MediaType("电影")
        mediainfo = self._recognize_media(meta, event_info.tmdb_id)
        if not mediainfo:
            logger.warn(f'标题：{title}，tmdbid：{event_info.tmdb_id}，指定tmdbid未识别到媒体信息，尝试仅使用标题识别')
            mediainfo = self._recognize_media(meta, None)
            if not mediainfo:
                logger.error('仍然未识别到媒体信息，请检查TMDB网络连接...')
        return mediainfo

    def _apply_tv_status(self, title: str, season_id: int, episode_id: int, status: str, action: str,
                         event_info: WebhookEventInfo, processed_items: Dict, quiet: bool = False,
                         mediainfo: Optional[MediaInfo] = None):
        """解析剧集名称并同步豆瓣状态，供起播/进度/看完三条路径复用。"""
        key = self.format_title(title, season_id)
        if self._skip_sync(processed_items, key, status, quiet=quiet):
            return
        if mediainfo is None:
            mediainfo = self._resolve_tv_media(title, season_id, event_info)
        if not mediainfo:
            # 识别不可靠时仍同步豆瓣状态，只是不写海报，避免同名剧集串台
            logger.warn(f"{key} 未确认可靠的 TMDB 媒体，本次同步不更新海报")
        logger.info(f"{key} 第{season_id}季 第{episode_id}集 → {action}")
        sync_ret = self._sync_to_douban(
            key, status, event_info.item_type, processed_items,
            mediainfo.poster_path if mediainfo else "",
        )
        if sync_ret is not None:
            self._retry_pending(processed_items, exclude=key)

    def _process_tv_show(self, event_info: WebhookEventInfo, processed_items: Dict):
        identity = self._resolve_series_identity(event_info)
        if not identity:
            return
        title, season_id, episode_id = identity

        # 不标记第一集时保持原行为：第 1 集直接跳过
        if episode_id <= 1 and not self._first:
            logger.info("剧集第1集不标记，跳过")
            self._retry_pending(processed_items)
            return

        mediainfo = self._resolve_tv_media(title, season_id, event_info)
        episodes = (mediainfo.seasons.get(season_id, []) if mediainfo else []) or []
        total = len(episodes)
        if not mediainfo:
            # 看不完的场景以事件本身为准；没确认媒体就不再写海报
            logger.warn(f"{title} 未确认可靠的 TMDB 媒体，按已看完事件同步状态，本次不更新海报")

        title = self.format_title(title, season_id)

        if episode_id <= 1:
            status = "do"
            action = "第1集标记为在看"
        elif total and episode_id >= total:
            status = "collect"
            action = f"最后一集（共{total}集）标记为看过"
        elif not total:
            # 能走到这里说明事件已判定「看完」，集数未知时按事件本身记看过
            status = "collect"
            action = "已看完（TMDB 集数未知）标记为看过"
        else:
            status = "do"
            action = "标记为在看"

        if self._skip_sync(processed_items, title, status):
            self._retry_pending(processed_items)
            return

        logger.info(f"{title} 第{season_id}季 第{episode_id}集 → {action}")
        sync_ret = self._sync_to_douban(
            title, status, event_info.item_type, processed_items,
            mediainfo.poster_path if mediainfo else "",
        )
        if sync_ret is not None:
            self._retry_pending(processed_items, exclude=title)

    def _process_movie(self, event_info: WebhookEventInfo, processed_items: Dict):
        self._apply_movie_status(event_info.item_name, "collect", "→ 标记为看过",
                                 event_info, processed_items)

    def _retry_pending(self, processed_items: Dict, exclude: str = None):
        self._wait_process = self.get_data('wait') or {}
        # 同步成功会删除条目；当前事件已经尝试过的条目不在同一轮重复发送。
        for title, value in list(self._wait_process.items()):
            if title == exclude:
                continue
            logger.info(f"尝试同步: {title}")
            result = self._sync_to_douban(title, value["status"], value["type"],
                                          processed_items, value["poster_path"])
            if result is None:
                logger.warn("豆瓣访问不可用，停止本轮补同步，保留待同步条目")
                break

    def _recognize_media(self, meta: MetaInfo, tmdb_id: Optional[int]) -> Optional[MediaInfo]:
        recognize = MediaChain().recognize_media
        # 使用宿主版本标识选择 V2/V3 媒体识别接口。
        if not tmdb_id:
            # 识别过程可能回填媒体身份，按标题重试前需同时清除来源和 ID。
            for attr in ("tmdbid", "media_source", "media_id"):
                if hasattr(meta, attr):
                    setattr(meta, attr, None)
        if settings.VERSION_FLAG == "v3":
            identity = {"media_source": "themoviedb", "media_id": str(tmdb_id)} if tmdb_id else {}
            return recognize(meta=meta, mtype=meta.type, cache=True, **identity)
        return recognize(meta=meta, mtype=meta.type, tmdbid=tmdb_id, cache=True)

    def _sync_to_douban(self, title: str, status: str, mediaType: str, processed_items: Dict,
                        poster_path: str) -> Optional[bool]:
        """返回 True 表示成功、False 表示条目失败、None 表示豆瓣访问不可用。"""
        logger.info(f"开始尝试获取 {title} 豆瓣id")
        douban_helper = DoubanHelper(user_cookie=self._cookie)
        subject_name, subject_id = douban_helper.get_subject_id(title=title)

        if subject_id:
            logger.info(f"查询：{title} => 匹配豆瓣：{subject_name} https://movie.douban.com/subject/{subject_id}/")
            with lock:
                previous = (self.get_data('data') or {}).get(title) or processed_items.get(title) or {}
            # 已打好分的条目再次触发（多为重刷或继续看）时保留原评分，避免被覆盖成空
            rating = int(previous.get("rating") or 0)
            ret = douban_helper.set_watching_status(
                subject_id=subject_id, status=status, private=self._private, rating=rating or None
            )
            if ret:
                with lock:
                    current_data = self.get_data('data') or {}
                    latest_prev = current_data.get(title) or previous
                    latest_rating = int(latest_prev.get("rating") or 0)
                    current_data[title] = {
                        "subject_id": subject_id,
                        "subject_name": subject_name,
                        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "poster_path": poster_path or latest_prev.get("poster_path") or "",
                        "type": "电视剧" if mediaType == "TV" else "电影",
                        "status": status,
                        "rating": latest_rating,
                        "rated_at": latest_prev.get("rated_at"),
                    }
                    processed_items[title] = current_data[title]
                    wait_process = self.get_data('wait') or {}
                    wait_process.pop(title, None)
                    self._wait_process = wait_process
                    self.save_data('data', current_data)
                    self.save_data('wait', wait_process)
                logger.info(f"{title} 同步到档案成功")
                return True
            else:
                logger.error(f"{title} 同步到档案失败")
                with lock:
                    wait_process = self.get_data('wait') or {}
                    if title not in wait_process:
                        wait_process[title] = {
                            "subject_id": subject_id,
                            "subject_name": subject_name,
                            "status": status,
                            "poster_path": poster_path,
                            "type": mediaType
                        }
                        self._wait_process = wait_process
                        self.save_data('wait', wait_process)
                        logger.error(f"{title} 添加到待同步列表")
        else:
            logger.warn(f"获取 {title} subject_id 失败，本条目不存在于豆瓣，或请检查cookie")

        return None if douban_helper.unavailable else False

    @staticmethod
    def _season_number_from_title(title: str) -> Optional[int]:
        """读取明确的续季标记（支持第X季、第X个/部、SX、末尾数字、罗马数字）。"""
        text = (title or "").strip()
        roman_map = {"Ⅱ": 2, "Ⅲ": 3, "Ⅳ": 4, "Ⅴ": 5, "II": 2, "III": 3, "IV": 4, "V": 5}
        roman_match = re.search(r"(?:\s|^|[^A-Za-z])(Ⅱ|Ⅲ|Ⅳ|Ⅴ|II|III|IV|V)$", text)
        if roman_match:
            token = roman_match.group(1)
            if token in roman_map and len(text) > len(token):
                return roman_map[token]
        match = (re.match(r"^第([0-9一二三四五六七八九十]+)(?:个|季|部)", text)
                 or re.search(r"第([0-9一二三四五六七八九十]+)(?:季|部)$", text)
                 or re.search(r"(?:S|\s)([0-9]{1,2})$", text, re.I)
                 or re.search(r"[^0-9]([0-9]{1,2})$", text))
        if not match:
            return None
        number = match.group(1)
        if number.isdigit():
            val = int(number)
            return val if 1 <= val <= 30 else None
        nums = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
        if number == "十":
            return 10
        if "十" in number:
            left, _, right = number.partition("十")
            return (nums.get(left, 1) * 10 if left else 10) + nums.get(right, 0)
        return nums.get(number)

    @staticmethod
    def _field(obj, *names):
        for name in names:
            value = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
            if value not in (None, ""):
                return value
        return None

    @staticmethod
    def _normalize_media_name(value) -> str:
        text = re.sub(r"[！!·:：\s\-—、,，・]", "", str(value or ""))
        return re.sub(r"(特别篇|剧场版|篇)$", "", text).strip()

    @staticmethod
    def _parent_name_candidates(title: str, direct_title: str = "") -> List[str]:
        """从续季标题提取可能的母剧名称候选。"""
        title = (title or "").strip()
        candidates: List[str] = []
        if direct_title and direct_title != title and title.startswith(direct_title):
            candidates.append(direct_title.strip())
        if "之" in title:
            candidates.append(title.split("之", 1)[0].strip())
        # 序数前缀：第二个信号 -> 信号，第二季Signal -> Signal，第二部庆余年 -> 庆余年
        stripped = re.sub(r"^第[0-9一二三四五六七八九十]+(?:个|季|部)?的?\s*", "", title).strip()
        if stripped and stripped != title:
            candidates.append(stripped)
        # 显式季号后缀：庆余年 第二季 / 庆余年 S2 -> 庆余年
        stripped = re.sub(r"\s*(?:第[0-9一二三四五六七八九十]+(?:季|部)|[Ss]\s*[0-9]{1,2})$", "", title).strip()
        if stripped and stripped != title:
            candidates.append(stripped)
        # 末尾裸数字：生命奇观2 / 庆余年 2 -> 生命奇观 / 庆余年
        stripped = re.sub(r"\s*[0-9]{1,2}$", "", title).strip()
        if stripped and stripped != title:
            candidates.append(stripped)
        # 末尾罗马数字：某某Ⅱ / 某某 II -> 某某
        stripped = re.sub(r"\s*(?:Ⅱ|Ⅲ|Ⅳ|Ⅴ|II|III|IV|V)$", "", title).strip()
        if stripped and stripped != title:
            candidates.append(stripped)
        # 中文续季/完结后缀：仁医 完结篇 -> 仁医（TMDB 常将其收录为母剧的下一季）
        stripped = re.sub(
            r"\s*(?:完结篇|完結篇|完结编|完結編|最终篇|最終篇|终章|終章|"
            r"后篇|後篇|前篇|特别篇|特別篇|剧场版|劇場版)$",
            "", title).strip()
        if stripped and stripped != title:
            candidates.append(stripped)
        seen, result = set(), []
        for name in candidates:
            if name and name not in seen:
                seen.add(name)
                result.append(name)
        return result

    @staticmethod
    def _chapter_keyword(title: str, parent_name: str = "") -> str:
        text = (title or "").strip()
        if parent_name and text.startswith(parent_name):
            text = text[len(parent_name):]
        text = re.sub(r"^之", "", text).strip()
        return DouBanWatchLog._normalize_media_name(text)

    def _season_name_map(self, media) -> Dict[int, str]:
        names: Dict[int, str] = {}
        for info in getattr(media, "season_info", None) or []:
            number, name = self._field(info, "season_number"), self._field(info, "name")
            if number is not None and name:
                names[int(number)] = self._normalize_media_name(name)
        if not names:
            mid = self._field(media, "media_id", "tmdb_id")
            if mid:
                try:
                    raw = self._media_chain.tmdb_info(tmdbid=int(mid), mtype=MediaType.TV) or {}
                except Exception as err:
                    logger.debug(f"读取 TMDB {mid} 季名失败：{err}")
                    raw = {}
                for info in raw.get("seasons") or []:
                    number, name = info.get("season_number"), info.get("name")
                    if number is not None and name:
                        names[int(number)] = self._normalize_media_name(name)
        return names

    def _season_years_map(self, media, season_numbers=None) -> Dict[int, str]:
        """读取 TMDB 各季首播年份；若存在季号缺年份则补拉一次 tmdb_info。"""
        years = {int(k): str(v)[:4] for k, v in (getattr(media, "season_years", {}) or {}).items()
                 if str(k).isdigit() and v}
        for info in getattr(media, "season_info", None) or []:
            number = self._field(info, "season_number")
            air_date = self._field(info, "air_date")
            if number is not None and air_date:
                years[int(number)] = str(air_date)[:4]
        missing = (any(n not in years for n in season_numbers) if season_numbers else not years)
        if missing:
            mid = self._field(media, "media_id", "tmdb_id")
            if mid:
                try:
                    raw = self._media_chain.tmdb_info(tmdbid=int(mid), mtype=MediaType.TV) or {}
                    for info in raw.get("seasons") or []:
                        if info.get("season_number") is not None and info.get("air_date"):
                            years[int(info["season_number"])] = str(info["air_date"])[:4]
                except Exception as err:
                    logger.debug(f"读取 TMDB {mid} 季年份失败：{err}")
        return years

    def _match_season_by_chapter(self, media, keyword: str, preferred=None) -> Optional[int]:
        keyword = self._normalize_media_name(keyword)
        if not keyword:
            return None
        names = self._season_name_map(media)
        if not names:
            return None
        if preferred is not None and int(preferred) in names:
            return int(preferred)
        seasons = {int(k) for k in (getattr(media, "seasons", {}) or {}).keys() if str(k).isdigit()}
        exact = [n for n, name in names.items() if name == keyword and (not seasons or n in seasons)]
        if len(exact) == 1:
            return exact[0]
        partial = [n for n, name in names.items()
                   if (keyword in name or name in keyword) and (not seasons or n in seasons)]
        if len(partial) == 1:
            return partial[0]
        return None

    def _year_season(self, media, expected_year: str, preferred=None) -> Optional[int]:
        seasons = {int(k): v for k, v in (getattr(media, "seasons", {}) or {}).items()
                   if str(k).isdigit() and int(k) > 0 and v}
        if not seasons:
            return None
        if preferred is not None and int(preferred) in seasons:
            return int(preferred)
        if not expected_year:
            return None
        years = self._season_years_map(media, seasons.keys())
        matches = [n for n in seasons if years.get(n) == expected_year]
        if len(matches) == 1:
            return matches[0]
        if not matches and expected_year.isdigit():
            target_year = int(expected_year)
            near = [
                n for n in seasons
                if str(years.get(n) or "").isdigit() and abs(int(years[n]) - target_year) == 1
            ]
            if len(near) == 1:
                return near[0]
        return None

    def _wishlist_candidates(self, title: str, direct_media, mtype, expected_year: str,
                             explicit: Optional[int] = None, notes: Optional[List[str]] = None):
        candidates, seen = [], set()

        def add(media, kind, parent_name):
            mid = str(self._field(media, "media_id", "tmdb_id") or "")
            key = mid or id(media)
            if key in seen:
                return
            seen.add(key)
            candidates.append((media, kind, parent_name))

        if direct_media:
            add(direct_media, "direct", "")
        direct_title = getattr(direct_media, "title", "") if direct_media else ""
        parent_names = self._parent_name_candidates(title, direct_title)
        for root in parent_names:
            parent_meta = MetaInfo(root)
            parent_meta.type = mtype
            try:
                results = self._media_chain.search_medias(meta=parent_meta, media_source=MediaSource.TMDB)
            except Exception as err:
                logger.debug(f"母剧搜索失败 {root}：{err}")
                continue
            compact = self._normalize_media_name(root)
            exact_ids: List[str] = []
            partial_ids: List[str] = []
            for candidate in results or []:
                if self._field(candidate, "type") != MediaType.TV:
                    continue
                names = [self._field(candidate, field) for field in
                         ("title", "original_title", "original_name", "en_title")]
                names.extend(self._field(candidate, "names") or [])
                normalized = [self._normalize_media_name(name) for name in names if name]
                cid = self._field(candidate, "media_id", "tmdb_id", "id")
                if not cid:
                    continue
                cid = str(cid)
                if any(compact == norm for norm in normalized):
                    exact_ids.append(cid)
                elif any(compact in norm for norm in normalized):
                    partial_ids.append(cid)

            # 优先精确匹配；精确匹配为空时才退回子串匹配
            matched_ids = list(dict.fromkeys(exact_ids or partial_ids))
            if not matched_ids:
                continue
            if len(matched_ids) > 1:
                # 多个同名候选时，用目标季与首播年份二次消歧
                disambiguated = []
                for cid in matched_ids:
                    try:
                        cand_media = self._recognize_media(parent_meta, cid)
                    except Exception:
                        continue
                    if not cand_media:
                        continue
                    cand_seasons = {int(k) for k in (getattr(cand_media, "seasons", {}) or {}).keys()
                                    if str(k).isdigit() and int(k) > 0}
                    if explicit is not None and explicit not in cand_seasons:
                        continue
                    if expected_year:
                        cand_years = self._season_years_map(cand_media, cand_seasons)
                        if explicit is not None and cand_years.get(explicit) == expected_year:
                            disambiguated.append((cid, cand_media))
                        elif explicit is None and expected_year in cand_years.values():
                            disambiguated.append((cid, cand_media))
                    elif explicit is not None:
                        disambiguated.append((cid, cand_media))
                if len(disambiguated) == 1:
                    add(disambiguated[0][1], "parent", root)
                    continue
                if notes is not None:
                    notes.append(f"母剧「{root}」命中多个 TMDB 条目且无法消歧：{matched_ids}")
                continue
            try:
                parent = self._recognize_media(parent_meta, matched_ids[0])
            except Exception as err:
                logger.debug(f"母剧识别失败 {root}：{err}")
                continue
            if parent:
                add(parent, "parent", root)
        return candidates

    @staticmethod
    def _is_shell(media) -> bool:
        seasons = getattr(media, "seasons", {}) or {}
        episode_count = sum(len(eps or []) for key, eps in seasons.items()
                            if str(key).isdigit() and int(key) > 0)
        return bool(media and not getattr(media, "imdb_id", None)
                    and not getattr(media, "tvdb_id", None)
                    and not getattr(media, "overview", None)
                    and not getattr(media, "poster_path", None)
                    and episode_count <= 1)

    def _wishlist_subscribe_plans(self, douban_id: str, title: str):
        """
        生成一个想看条目的全部可尝试订阅方案 [(meta, media, season), ...]。

        严格锁定单个 TMDB 媒体：先用置信度选出唯一目标媒体（篇章名匹配 > 标题显式季号
        > TMDB 映射季号 > 首播年份匹配 > 单季直连兜底；同级优先母剧、排除空壳），
        只在该媒体内部的不同季号之间降级，绝不跨到独立条目等另一个 TMDB 条目。
        电影只有一个方案（季号 None）。
        """
        info = self._media_chain.douban_info(doubanid=douban_id)
        if not info or info.get("type") not in ("movie", "tv"):
            raise ValueError("未能读取豆瓣条目的电影/电视剧类型")
        mtype = MediaType.MOVIE if info.get("type") == "movie" else MediaType.TV
        year_match = re.search(r"(?:19|20)\d{2}", str(
            info.get("year") or info.get("release_date") or info.get("first_air_date") or ""))
        year = year_match.group(0) if year_match else ""

        mapped = self._media_chain.convert_media_identity(
            target_source=MediaSource.TMDB, media_source=MediaSource.Douban,
            media_id=str(douban_id), mtype=mtype,
        ) or {}
        tmdb_id = self._field(mapped, "id", "media_id", "tmdb_id")
        preferred = mapped.get("season")
        if preferred is not None:
            try:
                preferred = int(preferred)
            except (TypeError, ValueError):
                preferred = None

        base_meta = MetaInfo(title=title)
        base_meta.type = mtype
        direct_media = self._recognize_media(base_meta, tmdb_id) if tmdb_id else None
        if direct_media and direct_media.type != mtype:
            raise ValueError("豆瓣与 TMDB 媒体类型不一致")

        plans = []
        seen = set()

        def add(media, season):
            media_id = str(self._field(media, "media_id", "tmdb_id") or "")
            key = (media_id, int(season) if season is not None else 0)
            if not media_id or key in seen:
                return
            seen.add(key)
            plan_meta = MetaInfo(title=title)
            plan_meta.type = mtype
            if season is not None:
                plan_meta.begin_season = int(season)
            plan_meta.media_source = MediaSource.TMDB
            plan_meta.media_id = media_id
            plans.append((plan_meta, media, int(season) if season is not None else None))

        if mtype == MediaType.MOVIE:
            if direct_media:
                add(direct_media, None)
            return plans

        explicit = self._season_number_from_title(title)
        notes: List[str] = []
        candidates = self._wishlist_candidates(title, direct_media, MediaType.TV, year, explicit=explicit, notes=notes)
        # 豆瓣映射已精确命中独立条目且年份一致时，锁定该直连条目，
        # 避免「完结篇」等后缀被母剧候选拉回母剧的其它季。
        if year and any(
            kind == "direct" and not self._is_shell(media)
            and str(getattr(media, "year", "") or "")[:4] == year
            and (getattr(media, "seasons", {}) or {})
            for media, kind, _ in candidates
        ):
            candidates = [item for item in candidates if item[1] == "direct"]
        has_solid = any(not self._is_shell(candidate[0]) for candidate in candidates)
        parent_names = self._parent_name_candidates(title, getattr(direct_media, "title", "") if direct_media else "")

        if not candidates:
            tried = f"（已尝试母剧：{', '.join(parent_names)}）" if parent_names else ""
            detail = "；".join(notes) or f"未识别到 TMDB 对应条目{tried}"
            raise ValueError(detail)

        # 为每个候选媒体打分，选出唯一锁定的目标媒体：
        # 篇章名匹配(4) > 显式季号(3) > TMDB 映射(2) > 年份匹配(1) > 单季直连兜底(0)；
        # 同分优先母剧(kind_rank: 母剧=1, 直连=0)、排除空壳。
        best_media = None
        best_rank = (-1, -1)
        best_seasons = []
        reasons: List[str] = []
        for media, kind, parent_name in candidates:
            if has_solid and self._is_shell(media):
                continue
            mid = self._field(media, "media_id", "tmdb_id")
            mtitle = getattr(media, "title", "") or title
            seasons = {int(k) for k in (getattr(media, "seasons", {}) or {}).keys()
                       if str(k).isdigit() and int(k) > 0}
            if not seasons:
                reasons.append(f"已匹配《{mtitle}》(TMDB {mid})，但 TMDB 暂无可订阅的季集信息")
                continue
            parent_hint = parent_name or (getattr(media, "title", "") if kind == "direct" else "")
            keyword = self._chapter_keyword(title, parent_hint)
            chapter_season = self._match_season_by_chapter(media, keyword, preferred)
            year_season = self._year_season(media, year, preferred)
            hits = []  # (score, season)
            if chapter_season is not None and int(chapter_season) in seasons:
                hits.append((4, int(chapter_season)))
            if explicit is not None and int(explicit) in seasons:
                hits.append((3, int(explicit)))
            if preferred is not None and int(preferred) in seasons:
                hits.append((2, int(preferred)))
            if year_season is not None and int(year_season) in seasons:
                hits.append((1, int(year_season)))
            # 无续季标记且非空壳的直连条目：只有 1 季，或与母剧同名且含第 1 季时兜底选 S1
            if (not hits and kind == "direct" and not self._is_shell(media)
                    and explicit is None and not keyword):
                if len(seasons) == 1:
                    hits.append((0, next(iter(seasons))))
                elif 1 in seasons and self._normalize_media_name(title) == self._normalize_media_name(mtitle):
                    hits.append((0, 1))
            if not hits:
                if explicit is not None and explicit >= 2 and explicit not in seasons:
                    reasons.append(f"已匹配《{mtitle}》(TMDB {mid})，但 TMDB 尚未收录第 {explicit} 季")
                else:
                    years_map = self._season_years_map(media, seasons)
                    reasons.append(f"已匹配《{mtitle}》(TMDB {mid})，豆瓣年份 {year or '未知'} 未唯一匹配季（TMDB 季年份：{years_map}）")
                continue
            score = max(item[0] for item in hits)
            kind_rank = 1 if kind != "direct" else 0
            rank = (score, kind_rank)
            if rank > best_rank:
                best_media = media
                best_rank = rank
                best_seasons = sorted({int(s) for sc, s in hits if sc == score})

        if best_media is None:
            all_reasons = list(dict.fromkeys(reasons + notes))
            if all_reasons:
                raise ValueError("；".join(all_reasons))
            return plans
        # 只在锁定的这一个媒体内部生成方案（不同季号之间降级），不跨到其它 TMDB 条目
        for season in best_seasons:
            add(best_media, season)
        return plans

    @staticmethod
    def _normalize_wishlist_cron(value) -> str:
        """校验豆瓣想看同步的 Cron 表达式；为空或无效时回退默认值（每 6 小时一次）。"""
        cron = " ".join(str(value or "").split()) or DEFAULT_WISHLIST_CRON
        try:
            CronTrigger.from_crontab(cron, timezone=getattr(settings, "TZ", None))
            return cron
        except (TypeError, ValueError, KeyError) as err:
            logger.warn(f"豆瓣想看定时同步 Cron 表达式无效：{cron}（{err}），已回退默认 {DEFAULT_WISHLIST_CRON}")
            return DEFAULT_WISHLIST_CRON

    @staticmethod
    def _fetch_douban_rss(url: str) -> List[Dict[str, Any]]:
        """
        抓取并解析豆瓣 RSS，返回与宿主 RssHelper.parse 同构的条目列表。

        豆瓣 RSS 在 MoviePilot 的 RssHelper 链路里会于定时线程中超时返回空，
        这里改用插件自有的 RequestUtils + 标准库 XML 解析，不依赖宿主 RSS 栈。
        pubdate 归一化为 ISO 字符串，供下游 7 天窗口过滤使用。
        """
        response = RequestUtils(headers={"User-Agent": settings.USER_AGENT}).get_res(url)
        if response is None or getattr(response, "status_code", None) != 200:
            return []
        results: List[Dict[str, Any]] = []
        try:
            root = ET.fromstring(response.content)
        except Exception as err:
            logger.warn(f"解析豆瓣 RSS XML 失败：{err}")
            return []
        dc_date = "{http://purl.org/dc/elements/1.1/}date"
        for item in root.findall("./channel/item"):
            pubdate_raw = (item.findtext("pubDate")
                           or item.findtext(dc_date)
                           or item.findtext("pubdate") or "")
            pubdate = ""
            if pubdate_raw:
                try:
                    parsed = parsedate_to_datetime(pubdate_raw)
                    if parsed is not None:
                        pubdate = parsed.isoformat()
                except (TypeError, ValueError):
                    pubdate = ""
            results.append({
                "title": item.findtext("title") or "",
                "link": item.findtext("link") or "",
                "description": item.findtext("description") or "",
                "pubdate": pubdate,
            })
        return results

    def sync_wishlist(self):
        """读取豆瓣想看 RSS，按豆瓣 ID 识别并自动创建订阅。"""
        if not self._enable or not wishlist_lock.acquire(blocking=False):
            return
        try:
            self._sync_wishlist()
        finally:
            wishlist_lock.release()

    def _sync_wishlist(self):
        users = [u.strip() for u in (self._wishlist_users or "").split(",") if u.strip()]
        if not users:
            logger.warn("豆瓣想看同步未运行：请配置豆瓣用户 ID")
            return
        history = self.get_data("wishlist_history") or {}
        for user_id in users:
            url = f"https://www.douban.com/feed/people/{user_id}/interests"
            try:
                results = self._fetch_douban_rss(url)
            except Exception as err:
                logger.error(f"读取豆瓣想看 RSS 失败（{user_id}）：{err}")
                continue
            if not results:
                logger.warn(f"豆瓣用户 {user_id} 未返回 RSS 数据")
                continue
            logger.info(f"豆瓣用户 {user_id} RSS 拉取成功，共 {len(results)} 条")
            wish_count = 0
            new_subs = 0
            skipped = 0
            for item in results:
                title_text = str(item.get("title") or "")
                if title_text[:2] != "想看":
                    continue
                title = title_text[2:].strip()
                wish_count += 1
                link = str(item.get("link") or "")
                m = re.search(r"/subject/(\d+)", link)
                douban_id = m.group(1) if m else ""
                if not douban_id or (douban_id in history and history[douban_id].get("action") != "failed"):
                    skipped += 1
                    continue
                pubdate = item.get("pubdate")
                if pubdate:
                    try:
                        from datetime import timezone
                        if isinstance(pubdate, str):
                            pubdate = datetime.fromisoformat(pubdate.replace("Z", "+00:00"))
                        if pubdate.tzinfo is None:
                            pubdate = pubdate.replace(tzinfo=timezone.utc)
                        if (datetime.now(timezone.utc) - pubdate).days > self._wishlist_days:
                            skipped += 1
                            continue
                    except (TypeError, ValueError):
                        pass
                # 生成全部可尝试方案，逐个尝试；任一成功即停止，全部失败才记录失败并推送
                errors = []
                try:
                    plans = self._wishlist_subscribe_plans(douban_id, title)
                except Exception as err:
                    plans = []
                    errors.append(str(err))
                if not plans and not errors:
                    errors.append("TMDB 映射或目标季无法唯一确认，等待重试")

                succeeded = False
                action = None
                for meta, mediainfo, season in plans:
                    try:
                        seasons = getattr(mediainfo, "seasons", {}) or {}
                        if (mediainfo.type == MediaType.TV and season is not None
                                and season not in seasons and str(season) not in seasons):
                            resolved_id = self._field(mediainfo, "media_id", "tmdb_id")
                            raise ValueError(f"TMDB {resolved_id} 不含第 {season} 季")
                        exists, _ = self.downloadchain.get_no_exists_info(meta=meta, mediainfo=mediainfo)
                        this_action = "exist" if exists else "subscribe"
                        if not exists:
                            import asyncio
                            if settings.VERSION_FLAG == "v3":
                                # v3.3.5+ 的 async_add 强制要求 title/year 位置参数，
                                # 且支持 media_source + media_id 精确定位，避免重新识别偏差。
                                resolved_media_source = getattr(mediainfo, "media_source", None) or MediaSource.TMDB
                                resolved_media_id = str(self._field(mediainfo, "media_id", "tmdb_id") or "")
                                subscribe_result = asyncio.run(self.subscribechain.async_add(
                                    title=mediainfo.title, year=str(mediainfo.year or ""),
                                    mtype=mediainfo.type, season=season,
                                    media_source=resolved_media_source, media_id=resolved_media_id,
                                    username="豆瓣想看", exist_ok=True,
                                ))
                                # 新签名返回 (subscribe_id, message)：id 为 None 才算失败，
                                # 第二项在成功时是「新增订阅成功」等提示，不能当错误抛出。
                                if isinstance(subscribe_result, tuple):
                                    sub_id = subscribe_result[0] if subscribe_result else None
                                    if sub_id is None:
                                        err_msg = str(subscribe_result[1]) if len(subscribe_result) > 1 and subscribe_result[1] else "订阅失败"
                                        raise ValueError(err_msg)
                            else:
                                self.subscribechain.add(title=mediainfo.title, year=mediainfo.year,
                                                        mtype=mediainfo.type, tmdbid=mediainfo.tmdb_id,
                                                        season=season, exist_ok=True, username="豆瓣想看")
                        resolved_source = getattr(mediainfo, "media_source", None) or MediaSource.TMDB
                        history[douban_id] = {
                            "title": title, "media_source": getattr(resolved_source, "value", resolved_source),
                            "media_id": str(self._field(mediainfo, "media_id", "tmdb_id") or ""),
                            "tmdbid": self._field(mediainfo, "tmdb_id", "media_id"),
                            "season": season,
                            "type": str(mediainfo.type.value), "action": this_action,
                            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "error": "",
                        }
                        season_label = f" S{season:02d}" if season else ""
                        logger.info(f"豆瓣想看处理完成：{title} => TMDB "
                                    f"{self._field(mediainfo, 'tmdb_id', 'media_id')}{season_label} ({this_action})")
                        succeeded = True
                        action = this_action
                        if action == "subscribe":
                            new_subs += 1
                        break
                    except Exception as plan_err:
                        season_label = f" S{season:02d}" if season else ""
                        media_id = self._field(mediainfo, "media_id", "tmdb_id")
                        errors.append(f"TMDB {media_id}{season_label}：{plan_err}")
                        logger.warn(f"豆瓣想看方案失败 {title} [TMDB {media_id}{season_label}]：{plan_err}")

                if not succeeded:
                    err = "；".join(dict.fromkeys(errors)) or "未知错误"
                    previous = history.get(douban_id) or {}
                    history[douban_id] = {
                        "title": title, "action": "failed",
                        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "error": err,
                    }
                    logger.error(f"豆瓣想看订阅失败 {title} [{douban_id}]：{err}")
                    # 仅在首次失败或失败原因变化时推送，避免每个同步周期重复刷屏
                    if previous.get("action") != "failed" or previous.get("error") != err:
                        try:
                            self.post_message(
                                title="【豆瓣想看订阅失败】",
                                text=(f"{title}\n失败原因：{err}\n"
                                      f"豆瓣链接：https://movie.douban.com/subject/{douban_id}/\n"
                                      f"本轮已尝试所有可识别的订阅方案均失败，"
                                      f"将在下个同步周期自动重试，TMDB 补录后将自动成功。"),
                                mtype=NotificationType.Plugin,
                            )
                        except Exception as push_err:
                            logger.warn(f"推送豆瓣想看订阅失败通知失败：{push_err}")
                self.save_data("wishlist_history", history)
            logger.info(
                f"豆瓣用户 {user_id} 本轮想看同步完成：想看 {wish_count} 条，"
                f"新增订阅 {new_subs} 条，跳过(已处理/超期) {skipped} 条"
                + ("，本轮无新增订阅" if new_subs == 0 else ""))

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        """Vue 模式下配置页由 dist 暴露的 Config 组件渲染，这里只返回默认配置模型。"""
        return [], {
            "enable": False,
            "private": True,
            "first": True,
            "threshold": 80,
            "movie_watch_min_minutes": 30,
            "user": '',
            "exclude": '',
            "cookie": "",
            "wishlist_enabled": False,
            "wishlist_users": "",
            "wishlist_days": 7,
            "wishlist_onlyonce": False,
            "wishlist_cron": DEFAULT_WISHLIST_CRON,
            "pc_month": 3,
            "pc_num": 50,
            "mobile_month": 2,
            "mobile_num": 15,
        }

    def get_dashboard(self, **kwargs) -> Optional[Tuple[Dict[str, Any], Dict[str, Any], List[dict]]]:
        cols = {
            "cols": 12, "md": 12
        }
        mobile = self.is_mobile(kwargs.get('user_agent'))
        attrs = {"refresh": 600, "border": False}
        items = self.get_line_item(mobile=mobile)
        if not items:
            elements = [
                {
                    'component': 'div',
                    'props': {
                        'class': 'text-medium-emphasis text-body-2 text-center pa-6'
                    },
                    'text': '暂无观影记录'
                }
            ]
        else:
            elements = [
                {
                    'component': 'VRow',
                    'props': {},
                    'content': [
                        {
                            'component': 'VTimeline',
                            'props': {
                                'dot-color': '#AF85FD',
                                'direction': "vertical",
                                'style': 'padding: 1rem',
                                'hide-opposite': True,
                                'side': 'end',
                                'align': 'start'
                            },
                            "content": items
                        }
                    ]
                }
            ]

        return cols, attrs, elements

    def get_line_item(self, mobile: bool = False):
        data: Dict = self.get_data('data') or {}
        content = []

        # 按 (年, 月) 分组，避免跨年同月合并
        last_month_key = None
        current_month_item = None
        month_stats = {"collect": 0, "do": 0}
        now_year = datetime.now().year
        # 限制显示月数（最少 2 个月）
        limit_month = max(2, int((self._mobile_month if mobile else self._pc_month) or (2 if mobile else 3)))
        # 限制每月最多显示数
        limit_num = max(1, int((self._mobile_num if mobile else self._pc_num) or (15 if mobile else 50)))

        def finalize_month():
            if not current_month_item:
                return
            total_in_month = month_stats["collect"] + month_stats["do"]
            if month_stats["do"] and month_stats["collect"]:
                summary = f"看过 {month_stats['collect']} · 在看 {month_stats['do']}"
            elif month_stats["do"]:
                summary = f"在看 {month_stats['do']} 部"
            else:
                summary = f"看过 {total_in_month} 部"
            current_month_item["content"][0]["content"][0]["html"] += (
                f"<span class='text-sm font-normal text-medium-emphasis ml-2'>{summary}</span>"
            )
            current_month_item["content"][0]["content"][1]["content"] = \
                current_month_item["content"][0]["content"][1]["content"][:limit_num]
            content.append(current_month_item)

        # 将字典按照 timestamp 排序（历史记录可能缺少时间字段，用空串兜底）
        sorted_data = sorted(
            data.items(),
            key=lambda item: str(item[1].get('timestamp') or item[1].get('rated_at') or "")
        )

        for key, val in sorted_data[::-1]:
            if not isinstance(val, dict):
                continue
            # 先判定时间，缺时间的脏记录不参与展示，也避免无谓的媒体识别
            time_object = self._parse_dt(val.get('timestamp')) or self._parse_dt(val.get('rated_at'))
            if not time_object:
                continue
            subject_id = val.get('subject_id')
            if not subject_id:
                continue
            if not val.get('poster_path', ''):
                # 剧集走安全识别，避免《信号》这类同名条目补出错误海报
                mediainfo: MediaInfo = self._recognize_saved_media(
                    val.get("subject_name") or key,
                    "电视剧" if not val.get("type", '') else val.get("type"),
                )
                if mediainfo and mediainfo.poster_path:
                    poster_path = mediainfo.poster_path
                else:
                    continue
            else:
                poster_path = val.get('poster_path')

            poster_url = self._poster_url(poster_path)
            if not poster_url:
                continue
            if "/w300/" in poster_url:
                poster_url = poster_url.replace("/w300/", "/w200/")

            month_key = (time_object.year, time_object.month)
            if month_key != last_month_key:
                if last_month_key is not None:
                    finalize_month()
                    limit_month -= 1
                if limit_month <= 0:
                    current_month_item = None
                    break

                month_label = (
                    f"{time_object.month}月"
                    if time_object.year == now_year
                    else f"{time_object.year}年{time_object.month}月"
                )
                current_month_item = {
                    "component": "VTimelineItem",
                    "props": {
                        "size": "x-small",
                    },
                    "content": [
                        {
                            "component": "VCol",
                            'props': {
                                'style': 'padding: 0'
                            },
                            'content': [
                                {
                                    'component': 'h1',
                                    'props': {
                                        'style': 'padding: 0 0 0.75rem 0; font-weight: bold;',
                                        'class': 'text-base'
                                    },
                                    'html': month_label,
                                },
                                {
                                    'component': 'VRow',
                                    'props': {
                                        'style': 'padding: 0; margin: 0; gap: 6px;'
                                    },
                                    'content': []
                                }
                            ]
                        }
                    ]
                }
                month_stats = {"collect": 0, "do": 0}
                last_month_key = month_key

            status = val.get("status") or ("collect" if val.get("rating") else "do")
            month_stats["collect" if status == "collect" else "do"] += 1
            subject_name = val.get("subject_name") or key
            status_label = "看过" if status == "collect" else "在看"
            href = (
                f"https://www.douban.com/doubanapp/dispatch?uri=/movie/{subject_id}?from=mdouban&open=app"
                if mobile
                else f"https://movie.douban.com/subject/{subject_id}/"
            )
            poster_w = "48px" if mobile else "66px"
            poster_h = "72px" if mobile else "99px"

            current_month_item["content"][0]["content"][1]["content"].append({
                "component": "a",
                'props': {
                    'href': href,
                    'target': '_blank',
                    'rel': 'noopener noreferrer',
                    'title': f"{subject_name}（{status_label}）",
                    'style': 'display: inline-block; text-decoration: none;'
                },
                "content": [
                    {
                        "component": "VCard",
                        "props": {
                            "class": "elevation-3",
                            "style": (
                                "position: relative; overflow: hidden; border-radius: 6px;"
                                + (" outline: 2px solid rgba(33, 150, 243, 0.7);" if status != "collect" else "")
                            )
                        },
                        "content": [
                            {
                                "component": "VImg",
                                "props": {
                                    "src": poster_url,
                                    "alt": subject_name,
                                    "cover": True,
                                    "style": f"width: {poster_w}; height: {poster_h};",
                                    "aspect-ratio": "2/3"
                                }
                            }
                        ]
                    }
                ]
            })

        finalize_month()
        return content

    @staticmethod
    def is_mobile(user_agent):
        mobile_keywords = [
            'Mobile', 'Android', 'Silk/', 'Kindle', 'BlackBerry', 'Opera Mini', 'Opera Mobi', 'iPhone', 'iPad'
        ]
        for keyword in mobile_keywords:
            if re.search(keyword, user_agent, re.IGNORECASE):
                return True
        return False

    @staticmethod
    def get_render_mode() -> Tuple[str, str]:
        """详情页使用 Vue 联邦组件渲染，才能支持点击打分"""
        return "vue", "dist/assets"

    def get_page(self) -> List[dict]:
        # Vue 模式下详情页由 dist/remoteEntry.js 暴露的 Page 组件渲染
        return None

    def get_state(self) -> bool:
        return self._enable

    def stop_service(self):
        if self._wishlist_timer:
            self._wishlist_timer.cancel()
            self._wishlist_timer = None

    def get_service(self) -> List[Dict[str, Any]]:
        if self._enable and self._wishlist_enabled and self._wishlist_users.strip():
            try:
                trigger = CronTrigger.from_crontab(
                    self._wishlist_cron or DEFAULT_WISHLIST_CRON,
                    timezone=getattr(settings, "TZ", None),
                )
            except (TypeError, ValueError, KeyError) as err:
                logger.error(f"豆瓣想看自动订阅 Cron 表达式无效：{self._wishlist_cron}（{err}），已跳过注册")
                return []
            return [{
                "id": "DouBanWatchLogWishlist",
                "name": "豆瓣想看自动订阅",
                "trigger": trigger,
                "func": self.sync_wishlist,
                "kwargs": {},
            }]
        return []

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        pass

    def get_api(self) -> List[Dict[str, Any]]:
        return [
            {
                "path": "/items",
                "endpoint": self.api_items,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "按月获取档案列表",
            },
            {
                "path": "/rate",
                "endpoint": self.api_rate,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "给条目打分",
            },
            {
                "path": "/played",
                "endpoint": self.api_played,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "手动标记为看过",
            },
        ]

    def api_items(
        self,
        page: int = Query(1, ge=1),
        size: int = Query(6, ge=1, le=24),
        keyword: str = Query("", description="按标题搜索"),
    ) -> schemas.Response:
        """
        按月分组返回档案记录。

        每年一月起按月倒序排列，当前月排在最前；每页按“月”分页，一页最多返回 size 个月。
        已打分条目与未打分条目混排，由前端用胶囊标记区分。
        """
        data: Dict = self.get_data("data") or {}
        keyword = (keyword or "").strip().lower()
        dirty = False

        rows = []
        for title, value in data.items():
            if not isinstance(value, dict):
                continue
            item_status = value.get("status") or ("collect" if value.get("rating") else "do")
            if keyword and keyword not in title.lower() and keyword not in str(value.get("subject_name", "")).lower():
                continue
            # 旧版本打分时会清掉时间字段，这里用打分时间兜底并回写，避免归到“时间未知”
            timestamp = value.get("timestamp") or value.get("rated_at") or ""
            if timestamp and not value.get("timestamp"):
                value["timestamp"] = timestamp
                dirty = True
            poster_path = value.get("poster_path") or self._recover_poster(title, value, data)
            if poster_path and not value.get("poster_path"):
                dirty = True
            rows.append({
                "title": title,
                "subject_id": value.get("subject_id"),
                "subject_name": value.get("subject_name") or title,
                "type": value.get("type") or "电影",
                "status": item_status,
                "rating": int(value.get("rating") or 0),
                "rated_at": value.get("rated_at"),
                "timestamp": timestamp,
                "month": timestamp[:7] if len(timestamp) >= 7 else "",
                "poster": self._poster_url(poster_path),
            })

        if dirty:
            self.save_data("data", data)

        # 月内按同步时间倒序；月分桶按最新记录倒序
        rows.sort(key=lambda row: row["timestamp"] or "", reverse=True)

        groups: List[Dict[str, Any]] = []
        index: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            key = row["month"] or "unknown"
            if key not in index:
                entry = {
                    "key": key,
                    "label": f"{key[:4]}年{int(key[5:7])}月" if (len(key) == 7 and key[:4].isdigit()) else "时间未知",
                    "count": 0,
                    "unrated": 0,
                    "items": [],
                }
                index[key] = entry
                groups.append(entry)
            entry = index[key]
            entry["items"].append(row)
            entry["count"] += 1
            if not row["rating"]:
                entry["unrated"] += 1

        total_months = len(groups)
        month_pages = max(1, (total_months + size - 1) // size)
        start = (page - 1) * size
        current_month = datetime.now().strftime("%Y-%m")

        return schemas.Response(success=True, data={
            "groups": groups[start:start + size],
            "page": page,
            "size": size,
            "pages": month_pages,
            "total": sum(entry["count"] for entry in groups),
            "unrated": sum(1 for row in rows if not row["rating"]),
            "has_more": start + size < total_months,
            "current_month": current_month,
        })

    def api_rate(self, payload: Dict[str, Any]) -> schemas.Response:
        """
        给某条记录打分；rating 传 0 表示清除评分。

        记录不再清理，海报与标题原样保留，便于前端按月归档展示。
        """
        title = str(payload.get("title") or "").strip()
        if not title:
            return schemas.Response(success=False, message="缺少标题")

        try:
            rating = int(payload.get("rating") or 0)
        except (TypeError, ValueError):
            return schemas.Response(success=False, message="评分必须是整数")
        if rating < 0 or rating > 5:
            return schemas.Response(success=False, message="评分范围是 1~5 星")

        data: Dict = self.get_data("data") or {}
        value = data.get(title)
        if not isinstance(value, dict) or not value.get("subject_id"):
            return schemas.Response(success=False, message="找不到该条目的豆瓣 ID，请重新同步一次")

        subject_id = str(value["subject_id"])
        status = value.get("status") or ("collect" if value.get("rating") else "do")
        helper = DoubanHelper(user_cookie=self._cookie)
        ok = helper.set_watching_status(
            subject_id=subject_id, status=status, private=self._private, rating=rating or None
        )
        if not ok:
            message = "豆瓣拒绝访问，请检查 Cookie 是否失效" if helper.unavailable else "豆瓣返回失败"
            logger.error(f"打分失败 {title}（{rating} 星）：{message}")
            return schemas.Response(success=False, message=message)

        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with lock:
            latest_data = self.get_data("data") or {}
            latest_val = latest_data.get(title) or value
            latest_data[title] = {
                **latest_val,
                "rating": rating or 0,
                "rated_at": now if rating else None,
            }
            self.save_data("data", latest_data)
        logger.info(f"{title} 评分更新为 {rating} 星" if rating else f"{title} 评分已清除")
        return schemas.Response(success=True, data={
            "rating": rating or 0,
            "rated_at": data[title].get("rated_at"),
        })

    def api_played(self, payload: Dict[str, Any]) -> schemas.Response:
        """
        把一条「在看」记录手动标记为「看过」，并同步豆瓣。
        """
        title = str(payload.get("title") or "").strip()
        if not title:
            return schemas.Response(success=False, message="缺少标题")

        data: Dict = self.get_data("data") or {}
        value = data.get(title)
        if not isinstance(value, dict) or not value.get("subject_id"):
            return schemas.Response(success=False, message="找不到该条目的豆瓣 ID，请重新同步一次")

        current = value.get("status") or ("collect" if value.get("rating") else "do")
        if current == "collect":
            return schemas.Response(success=True, data={
                "status": "collect",
                "timestamp": value.get("timestamp"),
            })

        subject_id = str(value["subject_id"])
        rating = int(value.get("rating") or 0)
        helper = DoubanHelper(user_cookie=self._cookie)
        ok = helper.set_watching_status(
            subject_id=subject_id, status="collect", private=self._private, rating=rating or None
        )
        if not ok:
            message = "豆瓣拒绝访问，请检查 Cookie 是否失效" if helper.unavailable else "豆瓣返回失败"
            logger.error(f"标记看过失败 {title}：{message}")
            return schemas.Response(success=False, message=message)

        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with lock:
            latest_data = self.get_data("data") or {}
            latest_val = latest_data.get(title) or value
            latest_data[title] = {**latest_val, "status": "collect", "timestamp": now}
            self.save_data("data", latest_data)
        logger.info(f"{title} 已手动标记为看过")
        return schemas.Response(success=True, data={"status": "collect", "timestamp": now})

    def _recognize_saved_media(self, name: str, media_type: str) -> Optional[MediaInfo]:
        """给已存记录补识别：剧集必须精确搜索且唯一命中，避免同名条目串台。"""
        meta = MetaInfo(name)
        meta.type = MediaType(media_type or "电影")
        if meta.type != MediaType.TV:
            return MediaChain().recognize_media(meta=meta, mtype=meta.type, cache=True)
        matched = {}
        for media_id in self._search_tv_media_ids(name, meta):
            candidate = self._recognize_media(meta, media_id)
            if candidate and candidate.type == MediaType.TV and candidate.poster_path:
                matched[media_id] = candidate
        if len(matched) == 1:
            return next(iter(matched.values()))
        if len(matched) > 1:
            logger.debug(f"{name} 补识别跳过：同名剧集命中多个 TMDB 条目 {list(matched)}")
        return None

    def _recover_poster(self, title: str, value: Dict[str, Any], data: Dict) -> str:
        """旧记录缺海报时补识别一次并写回；失败按天节流，避免每次请求都去识别。"""
        if value.get("poster_path"):
            return value["poster_path"]
        retry_at = self._parse_dt(value.get("poster_retry"))
        if retry_at and (datetime.now() - retry_at).total_seconds() < 86400:
            return ""
        try:
            mediainfo = self._recognize_saved_media(
                value.get("subject_name") or title, value.get("type") or "电影"
            )
            if mediainfo and mediainfo.poster_path:
                value["poster_path"] = mediainfo.poster_path
                value.pop("poster_retry", None)
                data[title] = value
                self.save_data("data", data)
                return mediainfo.poster_path
        except Exception as err:
            logger.warn(f"{title} 补全海报失败：{err}")
        value["poster_retry"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        data[title] = value
        self.save_data("data", data)
        return ""

    @staticmethod
    def _parse_dt(value) -> Optional[datetime]:
        """把存储里的时间字符串解析成 datetime，解析失败返回 None。"""
        if not value:
            return None
        try:
            return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _poster_url(poster_path: Optional[str]) -> str:
        """TMDB 海报转前端可用的中等尺寸地址"""
        if not poster_path:
            return ""
        if "/original/" in poster_path:
            return poster_path.replace("/original/", "/w300/")
        if poster_path.startswith("http"):
            return poster_path
        return f"https://image.tmdb.org/t/p/w300{poster_path}"

    @staticmethod
    def exclude_keyword(path: str, keywords: str) -> Dict[str, Any]:
        if not keywords:
            return {"ret": True, "message": "空关键词"}

        if not path:
            logger.warn('媒体路径为空,不执行过滤操作')
            return {"ret": True, "message": "媒体路径为空,不执行过滤操作"}

        keywords_list = re.split(r'[，,]', keywords)
        if any(k in path for k in keywords_list):
            return {"ret": False, "message": f"路径 {path} 包含 {keywords}"}

        return {"ret": True, "message": f"路径 {path} 不包含任何关键词 {keywords}"}

    @staticmethod
    def format_title(title: str, season_id: int) -> str:
        if season_id > 1:
            return f"{title} 第{season_id}季"
        else:
            return title
