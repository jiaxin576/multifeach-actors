"""Zero-key, zero-login WeChat Official Account (微信公众号) search & full-text scraper.

Supports:
1. New Sogou iWeixin SSR cards (www.sogou.com/iweixin) with direct mp.weixin.qq.com links.
2. Classic Sogou WeChat PC & WAP search pages with dynamic /link k/h signing & /approve activation.
3. Direct mp.weixin.qq.com article full-text extraction (#js_content & content_noencode)
   with optional automatic Playwright+OpenCV solver for wappoc_appmsgcaptcha.
4. Webhook push (Slack / Feishu / DingTalk / n8n) for workflow automation.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import datetime
import hashlib
import html
import random
import re
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import urllib.parse

from bs4 import BeautifulSoup, Tag
import requests
import urllib3

from .wappoc_solver import (
    ensure_verified_wechat_poc_session,
    fetch_sogou_search_via_playwright,
    load_cached_poc_session,
)

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

CHINA_TZ = datetime.timezone(datetime.timedelta(hours=8))

DEFAULT_PC_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
)

DEFAULT_WAP_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
)

WECHAT_MP_UA_LIST = [
    (
        "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Version/4.0 Chrome/126.0.0.0 Mobile Safari/537.36 "
        "MicroMessenger/8.0.50.2701(0x2800325B) WeChat/arm64 Weixin NetType/WIFI Language/zh_CN ABI/arm64"
    ),
    (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Mobile/15E148 MicroMessenger/8.0.50(0x18003237) NetType/WIFI Language/zh_CN"
    ),
]

WECHAT_DELETED_MARKERS = (
    "该内容已被发布者删除",
    "此内容因违规无法查看",
    "此内容暂时无法查看",
    "内容已被作者删除",
    "该公众号已被封禁",
    "此帐号已被屏蔽",
    "此账号已被屏蔽",
)


def _clean_text(text: str, max_chars: int = 0) -> str:
    raw = str(text or "")
    lines = []
    for line in raw.splitlines():
        cleaned = re.sub(r"[\u200b\u200c\u200d\ufeff\xa0]+", " ", line)
        cleaned = re.sub(r"[ \t]+", " ", cleaned).strip()
        if cleaned:
            lines.append(cleaned)
    out = "\n".join(lines).strip()
    if max_chars and max_chars > 0 and len(out) > max_chars:
        out = out[:max_chars].rstrip()
    return out


def _is_valid_wechat_body(text: str) -> bool:
    s = str(text or "").strip()
    if len(s) < 20:
        return False
    if any(marker in s[:200] for marker in WECHAT_DELETED_MARKERS):
        return False
    if "当前环境异常，完成验证后即可继续访问" in s[:200]:
        return False
    return True


def _parse_date_to_ts(date_str: str) -> int:
    s = str(date_str or "").strip()
    if not s:
        return 0
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        try:
            dt = datetime.datetime(
                int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=CHINA_TZ
            )
            return int(dt.timestamp())
        except ValueError:
            return 0
    now = datetime.datetime.now(CHINA_TZ)
    m_days = re.search(r"(\d+)\s*天前", s)
    if m_days:
        return int((now - datetime.timedelta(days=int(m_days.group(1)))).timestamp())
    m_hours = re.search(r"(\d+)\s*小时前", s)
    if m_hours:
        return int((now - datetime.timedelta(hours=int(m_hours.group(1)))).timestamp())
    m_mins = re.search(r"(\d+)\s*分钟前", s)
    if m_mins:
        return int((now - datetime.timedelta(minutes=int(m_mins.group(1)))).timestamp())
    if "昨天" in s:
        return int((now - datetime.timedelta(days=1)).timestamp())
    if "今天" in s or "刚刚" in s:
        return int(now.timestamp())
    return 0


def _ts_to_iso(ts: int) -> Tuple[str, str]:
    if ts <= 0:
        return "", ""
    dt = datetime.datetime.fromtimestamp(ts, tz=CHINA_TZ)
    return dt.strftime("%Y-%m-%dT%H:%M:%S+08:00"), dt.strftime("%Y-%m-%d")


class WechatOfficialAccountScraper:
    """Zero-login WeChat Official Account search & full-text extraction engine."""

    def __init__(
        self,
        *,
        timeout: int = 20,
        retries: int = 2,
        delay: float = 0.5,
        fetch_full_content: bool = True,
        enable_captcha_solver: bool = True,
        allow_summary_fallback: bool = True,
        max_content_chars: int = 5000,
        proxy_url: str = "",
        custom_cookies: str = "",
    ) -> None:
        self.timeout = timeout
        self.retries = max(0, retries)
        self.delay = max(0.0, delay)
        self.fetch_full_content = fetch_full_content
        self.enable_captcha_solver = enable_captcha_solver
        self.allow_summary_fallback = allow_summary_fallback
        self.max_content_chars = max(0, int(max_content_chars))
        self.proxy_url = proxy_url.strip()

        self._poc_lock = threading.Lock()
        self._wx_poc_cookies: Dict[str, str] = {}
        self._wx_poc_ua: str = DEFAULT_PC_UA

        self.session = self._make_session(DEFAULT_PC_UA)
        self._init_anonymous_session(custom_cookies)

    def _make_session(self, user_agent: str) -> requests.Session:
        sess = requests.Session()
        sess.verify = False
        sess.headers.update(
            {
                "User-Agent": user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Connection": "keep-alive",
            }
        )
        if self.proxy_url:
            sess.proxies = {"http": self.proxy_url, "https": self.proxy_url}
        return sess

    def _init_anonymous_session(self, custom_cookies: str = "") -> None:
        cached_poc = load_cached_poc_session()
        if cached_poc.get("cookies", {}).get("poc_sid"):
            self._wx_poc_cookies.update(cached_poc["cookies"])
            if cached_poc.get("user_agent"):
                self._wx_poc_ua = str(cached_poc["user_agent"])

        if custom_cookies:
            for part in custom_cookies.split(";"):
                if "=" in part:
                    k, v = part.split("=", 1)
                    k, v = k.strip(), v.strip()
                    if k:
                        self.session.cookies.set(k, v, domain=".sogou.com")
                        self._wx_poc_cookies[k] = v

        suv = str(int(time.time() * 1_000_000) + random.randint(0, 1000))
        self.session.cookies.set("SUV", suv, domain=".sogou.com")

    def _request_with_retry(
        self,
        sess: requests.Session,
        url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
    ) -> requests.Response:
        last_exc: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            try:
                return sess.get(url, headers=headers, timeout=self.timeout)
            except Exception as exc:
                last_exc = exc
                if attempt < self.retries:
                    time.sleep(0.8 * (attempt + 1))
        raise RuntimeError(f"HTTP GET failed ({url[:80]}): {last_exc}")

    @staticmethod
    def _sign_sogou_link(raw_href: str) -> str:
        href = raw_href.strip().replace("&amp;", "&")
        if href.startswith("//"):
            href = "https:" + href
        elif href.startswith("/"):
            href = "https://weixin.sogou.com" + href
        if "&k=" in href and "&h=" in href:
            return href
        idx = href.find("url=")
        if idx != -1:
            b = random.randint(1, 100)
            pos = idx + 4 + 21 + b
            if pos < len(href):
                c = href[pos]
                href = f"{href}&k={b}&h={c}"
        return href

    @staticmethod
    def _unwrap_wappoc_url(url: str) -> str:
        raw = str(url or "").strip()
        if "wappoc_appmsgcaptcha" not in raw:
            return raw
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(raw).query)
            if qs.get("target_url"):
                target = urllib.parse.unquote(qs["target_url"][0]).strip()
                if target.startswith("http"):
                    return target
        except Exception:
            pass
        return raw

    @classmethod
    def clean_wechat_url(cls, url: str, fallback: str = "") -> str:
        candidate = cls._unwrap_wappoc_url(url)
        if not candidate or "wappoc_appmsgcaptcha" in candidate:
            candidate = cls._unwrap_wappoc_url(fallback)
        if not candidate:
            return ""
        if candidate.startswith("http://mp.weixin.qq.com"):
            candidate = "https://" + candidate[len("http://") :]
        candidate = re.sub(r"#wechat_redirect$", "", candidate)
        candidate = re.sub(r"([?&])nwr_flag=1(&|$)", lambda m: m.group(1) if m.group(2) else "", candidate)
        return candidate.rstrip("?&")

    @staticmethod
    def _js_decode(val: str) -> str:
        if not val:
            return ""
        decoded = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), val)
        decoded = (
            decoded.replace(r"\n", "\n")
            .replace(r"\r", "")
            .replace(r"\'", "'")
            .replace(r'\"', '"')
            .replace(r"\\", "\\")
        )
        return html.unescape(decoded)

    @staticmethod
    def _extract_dom_text_and_images(content_el: Tag) -> Tuple[str, List[str]]:
        images: List[str] = []
        for img in content_el.select("img"):
            src = (img.get("data-src") or img.get("src") or "").strip()
            if src.startswith("//"):
                src = "https:" + src
            if src.startswith("http") and src not in images:
                images.append(src)

        soup_copy = BeautifulSoup(str(content_el), "html.parser")
        for bad in soup_copy.select("script, style, svg, iframe, mpvoice, qqmusic"):
            bad.decompose()
        for br in soup_copy.find_all("br"):
            br.replace_with("\n")
        block_tags = {
            "p", "section", "div", "h1", "h2", "h3", "h4", "h5", "h6",
            "li", "blockquote", "pre", "tr", "article", "header", "footer",
        }
        for tag in soup_copy.find_all(block_tags):
            tag.insert_before("\n")
            tag.insert_after("\n")

        lines: List[str] = []
        for line in soup_copy.get_text().splitlines():
            cleaned = re.sub(r"[\u200b\u200c\u200d\ufeff\xa0]+", " ", line)
            cleaned = re.sub(r"[ \t]+", " ", cleaned).strip()
            if cleaned and (not lines or lines[-1] != cleaned):
                lines.append(cleaned)
        return "\n".join(lines).strip(), images

    def _activate_approve(self, sess: requests.Session, html_text: str, search_url: str) -> None:
        try:
            m_uuid = re.search(r"['\"]?uuid['\"]?\s*[:=]\s*['\"]([0-9a-fA-F-]{20,})['\"]", html_text)
            m_tok = re.search(r"approve\?uuid=.*?token=.*?['\"]([0-9A-Za-z]{20,})['\"]", html_text)
            if m_uuid and m_tok:
                app_url = (
                    f"https://weixin.sogou.com/approve?uuid={m_uuid.group(1)}"
                    f"&token={m_tok.group(1)}&from=search"
                )
                sess.get(app_url, headers={"Referer": search_url}, timeout=8)
        except Exception:
            pass

    def _parse_iweixin_cards(self, html_text: str, search_url: str) -> List[Dict[str, Any]]:
        """Parse new Sogou iWeixin SSR cards (<article class='result-card'>)."""
        soup = BeautifulSoup(html_text, "html.parser")
        cards = soup.select("article.result-card")
        results: List[Dict[str, Any]] = []
        for card in cards:
            title_a = card.select_one('a[data-log*="title"]') or card.find("a", href=True)
            if not title_a:
                continue
            title = re.sub(r"\s+", " ", title_a.get_text(" ", strip=True)).strip()
            href = str(title_a.get("href") or "").strip()
            if not title or not href:
                continue

            summary_p = card.select_one('a[data-log*="summary"] p') or card.select_one('a[data-log*="summary"]')
            summary = re.sub(r"\s+", " ", summary_p.get_text(" ", strip=True)).strip() if summary_p else ""

            meta_spans = [
                s.get_text(strip=True)
                for s in card.select('a[data-log*="metainfo"] span')
                if s.get_text(strip=True)
            ]
            account_name = meta_spans[0] if meta_spans else ""
            date_text = meta_spans[1] if len(meta_spans) >= 2 else ""
            publish_ts = _parse_date_to_ts(date_text)

            cover_url = ""
            bg_div = card.select_one('[style*="background-image"]')
            if bg_div:
                m_bg = re.search(r"url\(['\"]?(https?://[^)'\"]+)['\"]?\)", str(bg_div.get("style") or ""))
                if m_bg:
                    raw_cover = m_bg.group(1)
                    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(raw_cover).query)
                    cover_url = qs["url"][0] if qs.get("url") else raw_cover

            direct_mp = self.clean_wechat_url(href) if "mp.weixin.qq.com" in href else ""
            results.append(
                {
                    "title": title,
                    "summary": summary,
                    "account_name": account_name,
                    "publish_ts": publish_ts,
                    "publish_date_raw": date_text,
                    "direct_mp_url": direct_mp,
                    "raw_href": "" if direct_mp else href,
                    "cover_url": cover_url,
                    "search_referer": search_url,
                    "page_cookies": {},
                    "page_ua": DEFAULT_PC_UA,
                }
            )
        return results

    def _parse_classic_sogou_items(
        self,
        html_text: str,
        search_url: str,
        page_cookies: Dict[str, str],
        page_ua: str,
    ) -> List[Dict[str, Any]]:
        """Parse classic Sogou WeChat PC (ul.news-list > li) and WAP (div.pic-list ul > li)."""
        soup = BeautifulSoup(html_text, "html.parser")
        li_list = soup.select("ul.news-list > li") or soup.select("div.pic-list ul > li")
        results: List[Dict[str, Any]] = []
        for li in li_list:
            a_tag = li.select_one("h3 a") or li.select_one("h4 a")
            if not a_tag:
                continue
            title = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True)).strip()
            raw_href = (a_tag.get("href") or "").strip()
            desc_el = li.select_one("p.txt-info") or li.select_one("p[data-type='article_summary']")
            summary = re.sub(r"\s+", " ", desc_el.get_text(" ", strip=True)).strip() if desc_el else ""
            acc_el = (
                li.select_one(".s-p .all-time-y2")
                or li.select_one(".s-p a.account")
                or li.select_one("p.time span.s2")
            )
            account_name = acc_el.get_text(strip=True) if acc_el else ""

            ts_m = re.search(r"timeConvert\(['\"](\d+)['\"]\)", str(li))
            publish_ts = int(ts_m.group(1)) if ts_m else 0
            if not publish_ts:
                ts_span = li.select_one("span[data-lastmodified]")
                if ts_span and str(ts_span.get("data-lastmodified") or "").isdigit():
                    publish_ts = int(ts_span.get("data-lastmodified"))

            cover_url = ""
            img_el = li.select_one(".img-box img") or li.select_one(".pic img")
            if img_el:
                thumb = (img_el.get("src") or "").strip()
                if thumb.startswith("//"):
                    thumb = "https:" + thumb
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(thumb).query)
                cover_url = qs["url"][0] if qs.get("url") else thumb

            direct_mp = self.clean_wechat_url(raw_href) if "mp.weixin.qq.com" in raw_href else ""
            results.append(
                {
                    "title": title,
                    "summary": summary,
                    "account_name": account_name,
                    "publish_ts": publish_ts,
                    "publish_date_raw": "",
                    "direct_mp_url": direct_mp,
                    "raw_href": "" if direct_mp else raw_href,
                    "cover_url": cover_url,
                    "search_referer": search_url,
                    "page_cookies": dict(page_cookies),
                    "page_ua": page_ua,
                }
            )
        return results

    def _resolve_sogou_redirect(
        self,
        raw_href: str,
        search_referer: str,
        page_cookies: Dict[str, str],
        page_ua: str,
    ) -> str:
        if not raw_href:
            return ""
        if "mp.weixin.qq.com" in raw_href:
            return self.clean_wechat_url(raw_href)

        signed_url = self._sign_sogou_link(raw_href)
        try:
            req_sess = self._make_session(page_ua or DEFAULT_PC_UA)
            for ck_k, ck_v in (page_cookies or self.session.cookies.get_dict()).items():
                req_sess.cookies.set(ck_k, ck_v, domain=".sogou.com")
                req_sess.cookies.set(ck_k, ck_v, domain="weixin.sogou.com")

            resp = self._request_with_retry(req_sess, signed_url, headers={"Referer": search_referer})
            text = resp.text

            m_app = re.search(
                r"approve\?uuid=['\"]\s*\+\s*['\"]([^'\"]+)['\"]\s*\+\s*['\"]&token=['\"]\s*\+\s*['\"]([^'\"]+)['\"]",
                text,
            )
            if m_app:
                approve_url = (
                    f"https://weixin.sogou.com/approve?uuid={m_app.group(1)}"
                    f"&token={m_app.group(2)}&from=inner"
                )
                try:
                    req_sess.get(approve_url, headers={"Referer": signed_url}, timeout=8)
                except Exception:
                    pass

            parts = re.findall(r"url\s*\+=\s*['\"]([^'\"]*)['\"]", text)
            if parts:
                real_url = "".join(parts).replace("@", "").strip()
                if real_url.startswith("http"):
                    return self.clean_wechat_url(real_url)

            m_direct = re.search(r"(https?://mp\.weixin\.qq\.com/s[^\s'\"<>]+)", text)
            if m_direct:
                return self.clean_wechat_url(html.unescape(m_direct.group(1)))
        except Exception as exc:
            print(f"[wechat-scraper] Redirect resolve warning: {exc}", file=sys.stderr)
        return signed_url

    def _request_mp_html(
        self,
        clean_mp_url: str,
        referer: str,
        poc_cookies: Dict[str, str],
        poc_ua: str,
    ) -> Tuple[str, str]:
        final_url = clean_mp_url
        wx_html = ""

        if poc_cookies.get("poc_sid"):
            wx_sess = self._make_session(poc_ua or DEFAULT_PC_UA)
            for ck_k, ck_v in poc_cookies.items():
                if ck_k and ck_v is not None:
                    wx_sess.cookies.set(ck_k, str(ck_v), domain="mp.weixin.qq.com")
            resp = self._request_with_retry(wx_sess, clean_mp_url, headers={"Referer": referer})
            final_url, wx_html = resp.url, resp.text
            if "wappoc_appmsgcaptcha" not in final_url and not (
                "环境异常" in wx_html and "js_content" not in wx_html
            ):
                return final_url, wx_html

        for wx_ua in WECHAT_MP_UA_LIST:
            wx_sess = self._make_session(wx_ua)
            resp = self._request_with_retry(wx_sess, clean_mp_url, headers={"Referer": referer})
            final_url, wx_html = resp.url, resp.text
            if "wappoc_appmsgcaptcha" not in final_url and not (
                "环境异常" in wx_html and "js_content" not in wx_html
            ):
                return final_url, wx_html

        return final_url, wx_html

    def fetch_article_detail(
        self,
        mp_url: str,
        *,
        referer: str = "https://www.sogou.com/",
    ) -> Dict[str, Any]:
        """Fetch and parse a single mp.weixin.qq.com article page."""
        clean_url = self.clean_wechat_url(mp_url)
        detail: Dict[str, Any] = {
            "url": clean_url,
            "title": "",
            "author": "",
            "accountName": "",
            "accountWechatId": "",
            "biz": "",
            "mid": "",
            "idx": "",
            "publish_ts": 0,
            "ipLocation": "",
            "coverUrl": "",
            "content": "",
            "images": [],
            "blocked": False,
            "deleted": False,
        }
        if not clean_url.startswith("http"):
            return detail

        try:
            with self._poc_lock:
                cur_cookies = dict(self._wx_poc_cookies)
                cur_ua = self._wx_poc_ua

            final_url, wx_html = self._request_mp_html(clean_url, referer, cur_cookies, cur_ua)
            is_blocked = "wappoc_appmsgcaptcha" in final_url or (
                "环境异常" in wx_html and "js_content" not in wx_html
            )

            if is_blocked and self.enable_captcha_solver:
                failed_sid = str(cur_cookies.get("poc_sid") or "")
                with self._poc_lock:
                    if self._wx_poc_cookies.get("poc_sid") and self._wx_poc_cookies.get("poc_sid") != failed_sid:
                        refreshed_cookies = dict(self._wx_poc_cookies)
                        refreshed_ua = self._wx_poc_ua
                        solver_html, solver_url = "", clean_url
                    else:
                        solver_res = ensure_verified_wechat_poc_session(
                            clean_url,
                            failed_poc_sid=failed_sid,
                            proxy_url=self.proxy_url,
                        )
                        if solver_res.get("ok") and solver_res.get("cookies", {}).get("poc_sid"):
                            self._wx_poc_cookies.update(solver_res["cookies"])
                            if solver_res.get("user_agent"):
                                self._wx_poc_ua = str(solver_res["user_agent"])
                        refreshed_cookies = dict(self._wx_poc_cookies)
                        refreshed_ua = self._wx_poc_ua
                        solver_html = str(solver_res.get("html") or "")
                        solver_url = str(solver_res.get("final_url") or clean_url)

                if solver_html and "wappoc_appmsgcaptcha" not in solver_url:
                    final_url, wx_html = solver_url, solver_html
                elif refreshed_cookies.get("poc_sid") and refreshed_cookies.get("poc_sid") != failed_sid:
                    final_url, wx_html = self._request_mp_html(
                        clean_url, referer, refreshed_cookies, refreshed_ua
                    )

            detail["url"] = self.clean_wechat_url(final_url, fallback=clean_url)

            if "wappoc_appmsgcaptcha" in final_url or (
                "环境异常" in wx_html and "js_content" not in wx_html
            ):
                detail["blocked"] = True
                return detail

            if "js_content" not in wx_html and any(m in wx_html for m in WECHAT_DELETED_MARKERS):
                detail["deleted"] = True
                return detail

            soup = BeautifulSoup(wx_html, "html.parser")
            if soup.select_one("#activity-name"):
                detail["title"] = soup.select_one("#activity-name").get_text(strip=True)
            if soup.select_one("#js_author_name"):
                detail["author"] = soup.select_one("#js_author_name").get_text(strip=True)
            if soup.select_one("#js_name"):
                detail["accountName"] = soup.select_one("#js_name").get_text(strip=True)

            content_el = soup.select_one("#js_content") or soup.select_one("#js_image_desc")
            if content_el:
                body_text, imgs = self._extract_dom_text_and_images(content_el)
                detail["content"] = _clean_text(body_text, self.max_content_chars)
                detail["images"] = imgs

            if not detail["content"]:
                m_noenc = re.search(
                    r"content_noencode\s*:\s*(?:JsDecode\()?['\"]((?:\\.|[^'\"\\])*)['\"]",
                    wx_html,
                )
                if m_noenc and m_noenc.group(1):
                    raw_note_html = self._js_decode(m_noenc.group(1))
                    note_text = BeautifulSoup(raw_note_html, "html.parser").get_text("\n", strip=True)
                    detail["content"] = _clean_text(note_text, self.max_content_chars)

            if not detail["title"]:
                m_title = re.search(
                    r"(?:var\s+msg_title\s*=\s*|(?<!\w)title\s*:\s*)(?:JsDecode\()?['\"]([^'\"]+)['\"]",
                    wx_html,
                )
                if m_title and m_title.group(1):
                    detail["title"] = self._js_decode(m_title.group(1)).strip()

            patterns = {
                "ct": r"\bvar\s+ct\s*=\s*['\"](\d+)['\"]",
                "ori_create_time": r"\b(?:ori_create_time|create_time)\s*[:=]\s*['\"]?(\d{9,11})",
                "msg_cdn_url": r"\bvar\s+msg_cdn_url\s*=\s*['\"]([^'\"]+)['\"]",
                "nickname": r"\bvar\s+nickname\s*=\s*htmlDecode\(['\"]([^'\"]*)['\"]\)",
                "user_name": r"\bvar\s+user_name\s*=\s*['\"]([^'\"]*)['\"]",
                "biz": r"\b(?:var\s+biz\s*=\s*|biz\s*:\s*|var\s+appuin\s*=\s*(?:['\"][^'\"]*['\"]\s*\|\|\s*)?)['\"]([A-Za-z0-9+/=]{8,})['\"]",
                "mid": r"\b(?:var\s+(?:mid|appmsgid)\s*=\s*(?:['\"][^'\"]*['\"]\s*\|\|\s*)?|mid\s*:\s*)['\"](\d{6,})['\"]",
                "idx": r"\b(?:var\s+(?:idx|msg_daily_idx)\s*=\s*|idx\s*:\s*)['\"](\d+)['\"]",
                "province_name": r"\bprovince_name\s*:\s*['\"]([^'\"]*)['\"]",
            }
            vars_found: Dict[str, str] = {}
            for k, pat in patterns.items():
                m = re.search(pat, wx_html)
                if m and m.group(1):
                    vars_found[k] = html.unescape(m.group(1).strip())

            ts_str = vars_found.get("ct") or vars_found.get("ori_create_time") or ""
            if ts_str.isdigit():
                detail["publish_ts"] = int(ts_str)
            if not detail["accountName"] and vars_found.get("nickname"):
                detail["accountName"] = vars_found["nickname"]
            detail["accountWechatId"] = vars_found.get("user_name", "")
            detail["biz"] = vars_found.get("biz", "")
            detail["mid"] = vars_found.get("mid", "")
            detail["idx"] = vars_found.get("idx", "")
            detail["ipLocation"] = vars_found.get("province_name", "")
            if vars_found.get("msg_cdn_url"):
                detail["coverUrl"] = vars_found["msg_cdn_url"]
        except Exception as exc:
            print(f"[wechat-scraper] Article detail fetch warning ({clean_url[:60]}): {exc}", file=sys.stderr)

        return detail

    def _fetch_search_candidates(self, query: str, max_pages: int = 3) -> List[Dict[str, Any]]:
        """Fetch raw candidates via Sogou WeChat (auto-handles new iWeixin SSR + classic PC/WAP)."""
        candidates: List[Dict[str, Any]] = []
        seen: set[str] = set()

        for page in range(1, max_pages + 1):
            page_items: List[Dict[str, Any]] = []
            # 1) Fast path: HTTP PC endpoint (redirects cleanly to www.sogou.com/iweixin OR classic PC)
            pc_url = "https://weixin.sogou.com/weixin?" + urllib.parse.urlencode(
                {
                    "type": "2",
                    "s_from": "input",
                    "query": query,
                    "ie": "utf8",
                    "page": str(page),
                }
            )
            try:
                resp = self._request_with_retry(
                    self.session, pc_url, headers={"Referer": "https://weixin.sogou.com/"}
                )
                if "result-card" in resp.text:
                    page_items = self._parse_iweixin_cards(resp.text, resp.url)
                else:
                    self._activate_approve(self.session, resp.text, resp.url)
                    page_items = self._parse_classic_sogou_items(
                        resp.text,
                        resp.url,
                        self.session.cookies.get_dict(),
                        DEFAULT_PC_UA,
                    )
                if not page_items:
                    print(
                        f"[wechat-scraper] HTTP search page {page} returned 0 items "
                        f"(status={resp.status_code}, len={len(resp.text)}, url={resp.url[:80]}). "
                        f"Falling back to Playwright Chromium...",
                        file=sys.stderr,
                    )
            except Exception as exc:
                print(
                    f"[wechat-scraper] HTTP search page {page} error: {exc}. "
                    f"Falling back to Playwright Chromium...",
                    file=sys.stderr,
                )

            # 2) Reliable browser fallback: Playwright Chromium (bypasses JA3 blocks, hydrates Next.js, solves TCaptcha)
            if not page_items:
                pw_proxy_candidates = [self.proxy_url, ""] if self.proxy_url else [""]
                for pw_proxy in pw_proxy_candidates:
                    pw_res = fetch_sogou_search_via_playwright(
                        pc_url,
                        proxy_url=pw_proxy,
                    )
                    pw_html = str(pw_res.get("html") or "")
                    pw_url = str(pw_res.get("final_url") or pc_url)
                    pw_cookies = pw_res.get("cookies") or {}
                    pw_ua = str(pw_res.get("user_agent") or DEFAULT_PC_UA)
                    if pw_cookies:
                        for ck_k, ck_v in pw_cookies.items():
                            self.session.cookies.set(ck_k, str(ck_v), domain=".sogou.com")
                    if "result-card" in pw_html:
                        page_items = self._parse_iweixin_cards(pw_html, pw_url)
                    elif pw_html:
                        page_items = self._parse_classic_sogou_items(pw_html, pw_url, pw_cookies, pw_ua)
                    print(
                        f"[wechat-scraper] Playwright search page {page} (proxy={'yes' if pw_proxy else 'no'}) "
                        f"returned {len(page_items)} candidate(s) (url={pw_url[:80]}).",
                        file=sys.stderr,
                    )
                    if page_items:
                        break

            # 3) Tertiary fallback: WAP endpoint (for minimal environments without Playwright)
            if not page_items:
                wap_sess = self._make_session(DEFAULT_WAP_UA)
                suv = str(int(time.time() * 1_000_000) + random.randint(0, 1000))
                wap_sess.cookies.set("SUV", suv, domain=".sogou.com")
                wap_url = "https://weixin.sogou.com/weixinwap?" + urllib.parse.urlencode(
                    {
                        "type": "2",
                        "s_from": "input",
                        "query": query,
                        "ie": "utf8",
                        "page": str(page),
                    }
                )
                try:
                    w_resp = self._request_with_retry(
                        wap_sess, wap_url, headers={"Referer": "https://weixin.sogou.com/"}
                    )
                    if "result-card" in w_resp.text:
                        page_items = self._parse_iweixin_cards(w_resp.text, w_resp.url)
                    else:
                        self._activate_approve(wap_sess, w_resp.text, w_resp.url)
                        page_items = self._parse_classic_sogou_items(
                            w_resp.text,
                            w_resp.url,
                            wap_sess.cookies.get_dict(),
                            DEFAULT_WAP_UA,
                        )
                except Exception as exc:
                    print(f"[wechat-scraper] WAP search page {page} warning: {exc}", file=sys.stderr)

            if not page_items:
                break

            added_this_page = 0
            for item in page_items:
                dedup = f"{item['account_name']}::{item['title']}"
                if dedup in seen:
                    continue
                seen.add(dedup)
                candidates.append(item)
                added_this_page += 1

            # New iWeixin returns up to ~47 items on page 1; stop early if pagination yields no new items
            if added_this_page == 0 or len(page_items) >= 30:
                break
            if self.delay > 0:
                time.sleep(self.delay)

        return candidates

    def search_articles(
        self,
        query: str,
        *,
        max_results: int = 15,
        account_filter: str = "",
        since_date: str = "",
    ) -> List[Dict[str, Any]]:
        """Search WeChat Official Account articles and optionally fetch full article text."""
        clean_q = str(query or "").strip()
        if not clean_q and account_filter:
            clean_q = account_filter.strip()
        if not clean_q:
            return []

        min_ts = _parse_date_to_ts(since_date) if since_date else 0
        max_pages = 5 if (min_ts or account_filter) else max(1, min(5, (max_results + 9) // 10))
        candidates = self._fetch_search_candidates(clean_q, max_pages=max_pages)

        filtered: List[Dict[str, Any]] = []
        acc_lower = account_filter.strip().lower()
        for c in candidates:
            if acc_lower and acc_lower not in c["account_name"].lower():
                continue
            if min_ts and c["publish_ts"] and c["publish_ts"] < min_ts:
                continue
            filtered.append(c)

        fetched_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        def _process_candidate(cand: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            mp_url = cand.get("direct_mp_url") or ""
            if not mp_url and cand.get("raw_href"):
                mp_url = self._resolve_sogou_redirect(
                    cand["raw_href"],
                    cand["search_referer"],
                    cand.get("page_cookies") or {},
                    cand.get("page_ua") or DEFAULT_PC_UA,
                )

            detail: Dict[str, Any] = {}
            if self.fetch_full_content and mp_url:
                detail = self.fetch_article_detail(mp_url, referer=cand.get("search_referer") or "https://www.sogou.com/")

            if detail.get("deleted"):
                return None

            full_body = detail.get("content") or ""
            if _is_valid_wechat_body(full_body):
                content = full_body
                content_source = "full_article"
            elif not self.fetch_full_content or self.allow_summary_fallback:
                content = _clean_text(cand.get("summary") or "", self.max_content_chars)
                content_source = "search_summary"
            else:
                return None

            pub_ts = detail.get("publish_ts") or cand.get("publish_ts") or 0
            if min_ts and pub_ts and pub_ts < min_ts:
                return None

            published_at, publish_date = _ts_to_iso(pub_ts)
            if not publish_date and cand.get("publish_date_raw"):
                publish_date = cand["publish_date_raw"]

            title = detail.get("title") or cand.get("title") or ""
            account_name = detail.get("accountName") or cand.get("account_name") or ""
            final_url = detail.get("url") or mp_url
            mid = detail.get("mid") or ""
            idx = detail.get("idx") or "1"
            article_id = (
                f"{mid}_{idx}"
                if mid
                else hashlib.md5(f"{account_name}::{title}".encode("utf-8")).hexdigest()[:16]
            )

            return {
                "articleId": article_id,
                "title": title,
                "url": final_url,
                "accountName": account_name,
                "accountWechatId": detail.get("accountWechatId") or "",
                "author": detail.get("author") or "",
                "publishedAt": published_at,
                "publishDate": publish_date,
                "summary": _clean_text(cand.get("summary") or ""),
                "content": content,
                "contentLength": len(content),
                "contentSource": content_source,
                "coverUrl": detail.get("coverUrl") or cand.get("cover_url") or "",
                "images": detail.get("images") or [],
                "ipLocation": detail.get("ipLocation") or "",
                "biz": detail.get("biz") or "",
                "mid": mid,
                "fetchedAt": fetched_at,
            }

        results: List[Dict[str, Any]] = []
        pool_slice = filtered[: max_results + 10]
        if not self.fetch_full_content:
            for cand in pool_slice:
                rec = _process_candidate(cand)
                if rec:
                    results.append(rec)
                if len(results) >= max_results:
                    break
        else:
            with ThreadPoolExecutor(max_workers=min(4, max(1, len(pool_slice)))) as pool:
                for rec in pool.map(_process_candidate, pool_slice):
                    if rec:
                        results.append(rec)
                    if len(results) >= max_results:
                        break
        return results[:max_results]

    def extract_articles_by_urls(self, urls: List[str]) -> List[Dict[str, Any]]:
        """Directly extract full text and metadata from a list of mp.weixin.qq.com URLs."""
        fetched_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        results: List[Dict[str, Any]] = []
        for raw_url in urls:
            clean_url = self.clean_wechat_url(raw_url)
            if not clean_url:
                continue
            detail = self.fetch_article_detail(clean_url)
            if detail.get("deleted"):
                continue
            content = detail.get("content") or ""
            published_at, publish_date = _ts_to_iso(detail.get("publish_ts") or 0)
            mid = detail.get("mid") or ""
            idx = detail.get("idx") or "1"
            article_id = (
                f"{mid}_{idx}"
                if mid
                else hashlib.md5(clean_url.encode("utf-8")).hexdigest()[:16]
            )
            results.append(
                {
                    "articleId": article_id,
                    "title": detail.get("title") or "",
                    "url": detail.get("url") or clean_url,
                    "accountName": detail.get("accountName") or "",
                    "accountWechatId": detail.get("accountWechatId") or "",
                    "author": detail.get("author") or "",
                    "publishedAt": published_at,
                    "publishDate": publish_date,
                    "summary": content[:200],
                    "content": content,
                    "contentLength": len(content),
                    "contentSource": "full_article" if _is_valid_wechat_body(content) else "blocked",
                    "coverUrl": detail.get("coverUrl") or "",
                    "images": detail.get("images") or [],
                    "ipLocation": detail.get("ipLocation") or "",
                    "biz": detail.get("biz") or "",
                    "mid": mid,
                    "fetchedAt": fetched_at,
                }
            )
        return results


def send_webhook_notification(
    webhook_url: str,
    items: List[Dict[str, Any]],
    *,
    source_label: str = "wechat-official-account-scraper",
    timeout: int = 10,
) -> Dict[str, Any]:
    """Push newly extracted WeChat articles to Slack / Feishu / DingTalk / n8n webhooks."""
    if not webhook_url or not webhook_url.startswith(("http://", "https://")):
        return {"sent": False, "reason": "no_webhook_url"}
    if not items:
        return {"sent": False, "reason": "empty_items"}

    lines = [f"[{source_label}] {len(items)} WeChat article(s) extracted:"]
    for it in items[:10]:
        lines.append(
            f"- [{it.get('accountName') or 'WeChat'}] {it.get('title')} ({it.get('publishDate')}) {it.get('url')}"
        )
    text_msg = "\n".join(lines)
    payload = {
        "source": source_label,
        "count": len(items),
        "text": text_msg,
        "msg_type": "text",
        "content": {"text": text_msg},
        "items": items[:20],
    }
    try:
        resp = requests.post(webhook_url, json=payload, timeout=timeout)
        return {"sent": resp.ok, "statusCode": resp.status_code, "count": len(items)}
    except Exception as exc:
        return {"sent": False, "error": str(exc), "count": len(items)}


def run_wechat_task(actor_input: Dict[str, Any]) -> Dict[str, Any]:
    """Execute a complete WeChat Official Account scraping task from an Apify-compatible input dict."""
    mode = str(actor_input.get("mode") or "search").strip().lower()
    query = str(actor_input.get("query") or "").strip()
    account_filter = str(actor_input.get("accountFilter") or "").strip()
    article_urls = actor_input.get("articleUrls") or []
    if isinstance(article_urls, str):
        article_urls = [u.strip() for u in article_urls.split(",") if u.strip()]

    max_results = max(1, min(50, int(actor_input.get("maxResults") or 15)))
    since_date = str(actor_input.get("sinceDate") or "").strip()
    fetch_full_content = bool(actor_input.get("fetchFullContent", True))
    enable_captcha_solver = bool(actor_input.get("enableCaptchaSolver", True))
    allow_summary_fallback = bool(actor_input.get("allowSummaryFallback", True))
    max_content_chars = int(actor_input.get("maxContentChars", 5000))
    webhook_url = str(actor_input.get("webhookUrl") or "").strip()
    proxy_url = str(actor_input.get("proxyUrl") or "").strip()

    scraper = WechatOfficialAccountScraper(
        fetch_full_content=fetch_full_content,
        enable_captcha_solver=enable_captcha_solver,
        allow_summary_fallback=allow_summary_fallback,
        max_content_chars=max_content_chars,
        proxy_url=proxy_url,
    )

    if mode == "article" or (article_urls and not query):
        mode = "article"
        items = scraper.extract_articles_by_urls(article_urls)
    else:
        items = scraper.search_articles(
            query=query,
            max_results=max_results,
            account_filter=account_filter,
            since_date=since_date,
        )

    webhook_res = send_webhook_notification(webhook_url, items) if webhook_url else None
    return {
        "mode": mode,
        "query": query,
        "accountFilter": account_filter,
        "total": len(items),
        "webhook": webhook_res,
        "items": items,
    }
