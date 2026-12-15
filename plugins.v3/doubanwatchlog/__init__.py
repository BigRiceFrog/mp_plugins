import threading
from datetime import datetime
from typing import Dict, Any, Optional, Tuple, List

from fastapi import Query

from app import schemas
from app.chain.media import MediaChain
from app.core.config import settings
from app.core.event import eventmanager, Event
from app.core.metainfo import MetaInfo
from app.plugins import _PluginBase
from app.plugins.doubanwatchlog.DoubanHelper import DoubanHelper
from app.schemas import WebhookEventInfo, MediaInfo
from app.schemas.types import EventType, MediaType
import re
from app.log import logger

lock = threading.Lock()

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
# 档案列表接口单页上限，避免前端一次拉全量
MAX_PAGE_SIZE = 100


class DouBanWatchLog(_PluginBase):
    # 插件名称
    plugin_name = "豆瓣观影记录同步"
    # 插件描述
    plugin_desc = "按进度同步豆瓣：剧集第 1 集达到阈值、第 2 集起起播记「在看」，最后一集达到阈值记「看过」；电影起播即记「在看」，达到阈值记「看过」。已看过的条目二刷不降级。插件页按月归档，支持点星打分与手动标记看过。"
    # 插件图标
    plugin_icon = "douban.png"
    # 插件版本
    plugin_version = "1.0.1"
    # 插件作者
    plugin_author = "honue, BigRiceFrog"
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

    _pc_month = None
    _pc_num = None
    _mobile_month = None
    _mobile_num = None

    _wait_process: Dict = None

    def init_plugin(self, config: dict = None):
        config = config or {}
        self._enable = config.get("enable", False)
        self._private = config.get("private", True)
        self._first = config.get("first", True)
        self._user = config.get("user", "")
        self._exclude = config.get("exclude", "")
        self._cookie = config.get("cookie", "")

        self._threshold = float(config.get("threshold") or 80)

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

    @eventmanager.register(EventType.WebhookMessage)
    def sync_log(self, event: Event):
        """
        按播放事件同步豆瓣状态：

        - 剧集：第 1 集进度达到阈值记「在看」；第 2 集起起播即记「在看」；最后一集达到阈值记「看过」
        - 电影：起播即记「在看」，达到阈值或标记已播放记「看过」
        - 已经「看过」的条目继续观看（二刷三刷）不再降级为「在看」
        """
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
            self._apply_movie_status(event_info.item_name, "do", "起播即标记为在看",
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
        self._apply_movie_status(title, "do", "播放中，标记为在看",
                                 event_info, processed_items, quiet=True)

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

    def _resolve_tv_media(self, title: str, season_id: int, event_info: WebhookEventInfo) -> Optional[MediaInfo]:
        tmdb_id = event_info.tmdb_id
        # Jellyfin 剧集事件的 Provider_tmdb 指向单集，用它查剧集必然 404，
        # 直接按标题识别；Emby 已通过 SeriesId 补查剧集身份，media_id 是剧集 ID，可继续使用。
        if event_info.channel == "jellyfin":
            tmdb_id = None

        meta = MetaInfo(title)
        meta.begin_season = season_id
        meta.type = MediaType("电视剧")
        mediainfo = self._recognize_media(meta, tmdb_id)
        if not mediainfo:
            logger.warn(f'标题：{title}，tmdbid：{tmdb_id}，指定tmdbid未识别到媒体信息，尝试仅使用标题识别')
            mediainfo = self._recognize_media(meta, None)
            if not mediainfo:
                logger.error('仍然未识别到媒体信息，请检查TMDB网络连接...')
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
                self._retry_pending(processed_items)
                return
        logger.info(f"{key} 第{season_id}季 第{episode_id}集 → {action}")
        sync_ret = self._sync_to_douban(key, status, event_info.item_type, processed_items, mediainfo.poster_path)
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
        if not mediainfo:
            self._retry_pending(processed_items)
            return

        episodes = mediainfo.seasons.get(season_id, []) or []
        total = len(episodes)

        title = self.format_title(title, season_id)

        if episode_id <= 1:
            status = "do"
            action = "第1集标记为在看"
        elif total and episode_id >= total:
            # 集数未知时不能判定为最后一集，避免把中间集标成看过
            status = "collect"
            action = f"最后一集（共{total}集）标记为看过"
        else:
            status = "do"
            action = "标记为在看"

        if self._skip_sync(processed_items, title, status):
            self._retry_pending(processed_items)
            return

        logger.info(f"{title} 第{season_id}季 第{episode_id}集 → {action}")
        sync_ret = self._sync_to_douban(title, status, event_info.item_type, processed_items, mediainfo.poster_path)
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
            previous = processed_items.get(title) or {}
            # 已打好分的条目再次触发（多为重刷或继续看）时保留原评分，避免被覆盖成空
            rating = int(previous.get("rating") or 0)
            ret = douban_helper.set_watching_status(
                subject_id=subject_id, status=status, private=self._private, rating=rating or None
            )
            if ret:
                processed_items[title] = {
                    "subject_id": subject_id,
                    "subject_name": subject_name,
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "poster_path": poster_path or previous.get("poster_path") or "",
                    "type": "电视剧" if mediaType == "TV" else "电影",
                    "status": status,
                    "rating": rating,
                    "rated_at": previous.get("rated_at"),
                }

                if title in self._wait_process:
                    del self._wait_process[title]

                self.save_data('data', processed_items)
                self.save_data('wait', self._wait_process)
                logger.info(f"{title} 同步到档案成功")
                return True
            else:
                logger.error(f"{title} 同步到档案失败")
                if title not in self._wait_process:
                    self._wait_process[title] = {
                        "subject_id": subject_id,
                        "subject_name": subject_name,
                        "status": status,
                        "poster_path": poster_path,
                        "type": mediaType
                    }
                    self.save_data('wait', self._wait_process)
                    logger.error(f"{title} 添加到待同步列表")
        else:
            logger.warn(f"获取 {title} subject_id 失败，本条目不存在于豆瓣，或请检查cookie")

        return None if douban_helper.unavailable else False

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        """Vue 模式下配置页由 dist 暴露的 Config 组件渲染，这里只返回默认配置模型。"""
        return [], {
            "enable": False,
            "private": True,
            "first": True,
            "threshold": 80,
            "user": '',
            "exclude": '',
            "cookie": "",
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
        elements = [
            {
                'component': 'VRow',
                'props': {
                },
                'content': [
                    {
                        'component': 'VTimeline',
                        'props': {
                            'dot-color': '#AF85FD',
                            'direction': "vertical",
                            'style': 'padding: 1rem 1rem 1rem 1rem',
                            'hide-opposite': True,
                            'side': 'end',
                            'align': 'start'
                        },
                        "content": self.get_line_item(mobile=mobile)
                    }
                ]
            }
        ]

        return cols, attrs, elements

    def get_line_item(self, mobile: bool = False):
        """
        processed_items[f"{title}"] = {
                        "subject_id": subject_id,
                        "subject_name": subject_name,
                        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    }
        """
        data: Dict = self.get_data('data') or {}
        content = []

        # 按月分组
        last_month = None
        current_month_item = None
        # 限制显示月数
        limit_month = self._mobile_month if mobile else self._pc_month
        limit_month -= 1
        # 限制每月最多显示数
        limit_num = self._mobile_num if mobile else self._pc_num

        # 将字典按照 timestamp 排序（历史记录可能缺少时间字段，用空串兜底）
        sorted_data = sorted(data.items(),
                             key=lambda item: str(item[1].get('timestamp') or item[1].get('rated_at') or ""))

        for key, val in sorted_data[::-1]:
            if not isinstance(val, dict):
                continue
            # 先判定时间，缺时间的脏记录不参与展示，也避免无谓的媒体识别
            time_object = self._parse_dt(val.get('timestamp')) or self._parse_dt(val.get('rated_at'))
            if not time_object:
                continue
            if not val.get('poster_path', ''):
                meta = MetaInfo(val.get("subject_name"))
                meta.type = MediaType("电视剧" if not val.get("type", '') else val.get("type"))
                # 识别媒体信息
                mediainfo: MediaInfo = MediaChain().recognize_media(meta=meta, mtype=meta.type,
                                                                    cache=True)
                if mediainfo:
                    poster_path = mediainfo.poster_path
                else:
                    continue
            else:
                poster_path = val.get('poster_path')

            if time_object.month != last_month or last_month is None:
                if limit_month < 1:
                    break
                if last_month:
                    num_movies = len(current_month_item["content"][0]["content"][1]["content"])
                    current_month_item["content"][0]["content"][0][
                        "html"] += f"<span class='text-sm font-normal'>看过{num_movies}部</span>"
                    # 截取limit_num
                    current_month_item["content"][0]["content"][1]["content"] = \
                        current_month_item["content"][0]["content"][1]["content"][:limit_num]
                    content.append(current_month_item)
                    limit_month -= 1

                # 新的一月
                # 初始化 current_month_item 模板
                current_month_item = {
                    "component": "VTimelineItem",
                    "props": {
                        "size": "x-small",
                    },
                    "content": [
                        {
                            "component": "VCol",
                            'props': {
                                'style': 'padding: 0rem 0rem 0rem 0rem'
                            },
                            'content': [
                                {
                                    'component': 'h1',
                                    'props': {
                                        'style': 'padding:0rem 0rem 1rem 0rem;font-weight: bold;',
                                        'class': 'text-base'
                                    },
                                    'html': f"{time_object.month}月 ",
                                },
                                {
                                    'component': 'VRow',
                                    'props': {
                                        'style': 'padding: 0rem 0rem 0rem 0rem'
                                    },
                                    'content': []
                                }
                            ]
                        }
                    ]
                }
                last_month = time_object.month
            if not poster_path or (poster_path.count('original') < 1):
                continue
            current_month_item["content"][0]["content"][1]["content"].append({
                "component": "a",
                'props': {
                    'href': 'https://www.douban.com/doubanapp/dispatch?uri=/movie/' + val.get(
                        'subject_id') + '?from=mdouban&open=app',
                    'target': '_blank',
                    # 图片卡片间的间距 上 右 下 左
                    # 'style': 'padding: 1rem 0.5rem 1rem 0.5rem'
                    'style': 'padding: 0.2rem'
                },
                "content": [
                    {
                        "component": "VCard",
                        "props": {
                            "class": "elevation-4"
                        },
                        "content": [
                            {
                                "component": "VImg",
                                "props": {
                                    "src": poster_path.replace("/original/", "/w200/"),
                                    "style": "width:44px; height: 66px;" if mobile else "width:66px; height: 99px;",
                                    "aspect-ratio": "2/3"
                                }
                            }
                        ]
                    }
                ]
            })

        if current_month_item:
            num_movies = len(current_month_item["content"][0]["content"][1]["content"])
            current_month_item["content"][0]["content"][0][
                "html"] += f"<span class='text-sm font-normal'>看过{num_movies}部</span>"
            current_month_item["content"][0]["content"][1]["content"] = \
                current_month_item["content"][0]["content"][1]["content"][:limit_num]
            content.append(current_month_item)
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
        pass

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
        data[title] = {
            **value,
            "rating": rating or 0,
            "rated_at": now if rating else None,
        }
        self.save_data("data", data)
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
        data[title] = {**value, "status": "collect", "timestamp": now}
        self.save_data("data", data)
        logger.info(f"{title} 已手动标记为看过")
        return schemas.Response(success=True, data={"status": "collect", "timestamp": now})

    def _recover_poster(self, title: str, value: Dict[str, Any], data: Dict) -> str:
        """旧记录缺海报时补识别一次并写回；失败按天节流，避免每次请求都去识别。"""
        if value.get("poster_path"):
            return value["poster_path"]
        retry_at = self._parse_dt(value.get("poster_retry"))
        if retry_at and (datetime.now() - retry_at).total_seconds() < 86400:
            return ""
        try:
            meta = MetaInfo(value.get("subject_name") or title)
            meta.type = MediaType(value.get("type") or "电影")
            mediainfo: MediaInfo = MediaChain().recognize_media(meta=meta, mtype=meta.type, cache=True)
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
