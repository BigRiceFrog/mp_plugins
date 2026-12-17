import re
from http.cookies import SimpleCookie
from typing import List, Optional, Tuple
from urllib.parse import quote, unquote

import requests
from bs4 import BeautifulSoup
from app.helper.cookiecloud import CookieCloudHelper
from app.sdk.config import settings
from app.sdk.logging import logger
from app.sdk.media import MetaBase
from app.sdk.network import RequestUtils


class DoubanHelper:

    def __init__(self, user_cookie: str = None):
        """
        初始化豆瓣助手：
        1. 从插件配置或 CookieCloud 获取 cookie
        2. 组装基础请求头（不写死特定域名 Host，避免跨域名污染）
        3. 优先使用已有 ck；仅在有 cookie 且缺失 ck 时尝试刷新
        """
        self.unavailable = False
        raw_cookies = None
        if not user_cookie:
            self.cookiecloud = CookieCloudHelper()
            cookie_dict, msg = self.cookiecloud.download()
            if cookie_dict is None:
                logger.error(f"获取 CookieCloud 数据错误 {msg}")
                raw_cookies = {}
            else:
                raw_cookies = cookie_dict.get("douban.com")
        else:
            raw_cookies = user_cookie

        if isinstance(raw_cookies, dict):
            self.cookies = {str(k): str(v) for k, v in raw_cookies.items()}
        elif raw_cookies:
            self.cookies = {k: v.value for k, v in SimpleCookie(str(raw_cookies)).items()}
        else:
            self.cookies = {}

        self.cookies.pop("__utmz", None)

        self.base_headers = {
            'User-Agent': settings.USER_AGENT,
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Encoding': 'gzip, deflate',
            'Accept-Language': 'zh-CN,zh;q=0.8,en-US;q=0.6,en;q=0.4,en-GB;q=0.2,zh-TW;q=0.2',
            'Connection': 'keep-alive',
            'DNT': '1',
        }

        if not self.cookies:
            self.ck = ''
            self.unavailable = True
            logger.error("cookie 获取为空，请检查插件配置或 CookieCloud")
            return

        self.ck = self.cookies.get('ck') or ''
        if not self.ck:
            # 仅在有 cookie 但缺少 ck 时尝试刷新，避免覆盖用户配置中的有效 ck
            self.set_ck()
            self.ck = self.cookies.get('ck') or ''
        logger.debug(f"豆瓣登录态已初始化（cookie 字段数：{len(self.cookies)}，ck 存在：{bool(self.ck)}）")

        if not self.ck:
            logger.error("请求 ck 失败，请检查传入的 cookie 登录状态")

    def _build_headers(self, host: str, extra: Optional[dict] = None) -> dict:
        headers = dict(self.base_headers)
        headers["Host"] = host
        if self.cookies:
            headers["Cookie"] = ";".join(f"{key}={value}" for key, value in self.cookies.items())
        if extra:
            headers.update(extra)
        return headers

    def set_ck(self):
        """
        刷新 ck：
        - 优先保留旧 ck，避免刷新失败导致登录态不可用
        - 仅解析 Set-Cookie 中的 ck 字段，不依赖字段顺序
        """
        old_ck = self.cookies.get("ck")
        headers = self._build_headers("www.douban.com")

        try:
            response = requests.get("https://www.douban.com/", headers=headers, timeout=10)
        except Exception as e:
            self.unavailable = True
            logger.error(f"请求豆瓣首页获取 ck 失败: {e}")
            if old_ck:
                self.cookies["ck"] = old_ck
            return

        ck_str = response.headers.get('Set-Cookie', '')
        cookie = SimpleCookie()
        try:
            cookie.load(ck_str)
        except Exception:
            logger.debug("解析 Set-Cookie 失败")
        ck_cookie = cookie.get("ck")
        if ck_cookie and ck_cookie.value and ck_cookie.value != '"deleted"':
            self.cookies['ck'] = ck_cookie.value
        elif old_ck:
            self.cookies['ck'] = old_ck
        else:
            self.cookies['ck'] = ''

    def get_subject_id(self, title: str = None, meta: MetaBase = None) -> Tuple[Optional[str], Optional[str]]:
        """
        根据标题查询豆瓣条目并返回 (匹配标题, subject_id)。
        当前实现按搜索结果顺序返回首个有效命中项。
        """
        if not title and meta is not None:
            title = meta.title
        title = (title or "").strip()
        if not title or self.unavailable:
            return None, None

        url = f"https://www.douban.com/search?cat=1002&q={quote(title)}"
        headers = self._build_headers("www.douban.com")
        try:
            response = RequestUtils(headers=headers).get_res(url)
        except requests.RequestException:
            self.unavailable = True
            logger.error("搜索豆瓣连接异常，停止本轮补同步")
            return None, None
        if response is None:
            self.unavailable = True
            logger.error("搜索豆瓣无响应，停止本轮补同步")
            return None, None
        if response.status_code != 200:
            self.unavailable = True
            logger.error(f"搜索 {title} 失败 状态码：{response.status_code}")
            return None, None

        soup = BeautifulSoup(response.content, 'lxml')
        title_divs = soup.find_all("div", class_="title")
        subject_items: List[dict] = []
        for div in title_divs:
            a_tag = div.find("a", href=True)
            if not a_tag:
                continue
            item_title = a_tag.get_text(strip=True)
            if not item_title:
                continue
            link = unquote(a_tag["href"])
            if "subject/" not in link:
                continue
            match = re.search(r"subject/(\d+)/", link)
            if not match:
                continue
            subject_items.append({
                "title": item_title,
                "subject_id": match.group(1),
            })

        if not subject_items:
            logger.error(f"找不到 {title} 相关条目（HTTP {response.status_code}，响应长度：{len(response.text)}）")
            return None, None

        first = subject_items[0]
        logger.debug(f"豆瓣搜索命中：{first['title']} ({first['subject_id']})")
        return first["title"], first["subject_id"]

    def set_watching_status(self, subject_id: str, status: str = "do", private: bool = True,
                            rating: Optional[int] = None) -> bool:
        """
        同步豆瓣观影状态：
        - status: do（在看） / collect（看过）
        - rating: 1~5 星；None 表示不评分，传已有评分时不会改动原星级
        - 403 或连接异常视为访问不可用，不在本轮继续重试
        - 仅当响应 r == 0 视为成功
        """
        if self.unavailable:
            return False
        if not self.ck:
            self.unavailable = True
            logger.error("缺少豆瓣 ck，无法同步状态，请检查 Cookie 登录态")
            return False

        headers = self._build_headers("movie.douban.com", {
            "Referer": f"https://movie.douban.com/subject/{subject_id}/",
            "Origin": "https://movie.douban.com",
        })
        # 豆瓣只接受 1~5 的整数星，0 或越界一律按“不评分”处理
        rating_value = ""
        if rating is not None:
            try:
                stars = int(rating)
            except (TypeError, ValueError):
                stars = 0
            if 1 <= stars <= 5:
                rating_value = str(stars)

        data_json = {
            "ck": self.ck,
            "interest": status,
            "rating": rating_value,
            "foldcollect": "U",
            "tags": "",
            "comment": "",
        }
        if private:
            data_json["private"] = "on"

        try:
            response = requests.post(
                url=f"https://movie.douban.com/j/subject/{subject_id}/interest",
                headers=headers,
                data=data_json,
                timeout=10,
            )
        except Exception as e:
            self.unavailable = True
            logger.error(f"同步豆瓣状态失败: {e}")
            return False

        if response.status_code == 200:
            try:
                payload = response.json()
                ret = payload.get("r")
            except Exception:
                self.unavailable = True
                logger.error("豆瓣响应不是有效 JSON，停止本轮补同步")
                return False

            if str(payload.get("code")) in {"401", "403", "429"}:
                self.unavailable = True
                logger.error(f"豆瓣拒绝访问，错误码：{payload.get('code')}")
                return False
            # 未开播 {"r": false}
            if isinstance(ret, bool) and ret is False:
                logger.error(f"douban_id: {subject_id} 未开播")
                return False

            # False == 0，必须先排除布尔值，避免把条目失败误判为成功。
            if ret == 0:
                return True

            logger.error(f"豆瓣返回异常：{response.text[:300]}")
            return False

        self.unavailable = True
        logger.error(f"豆瓣请求失败，状态码：{response.status_code}，停止本轮补同步")
        return False


if __name__ == "__main__":
    doubanHelper = DoubanHelper()
    subject_title, subject_id = doubanHelper.get_subject_id("太阳的后裔")
