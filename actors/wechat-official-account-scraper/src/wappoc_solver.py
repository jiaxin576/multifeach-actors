"""Automatic verifier for WeChat MP `wappoc_appmsgcaptcha` slider challenge.

Solves Tencent TCaptcha slider verification via Xvfb + Playwright + OpenCV
when anonymous requests to mp.weixin.qq.com trigger environment verification,
and caches the resulting `poc_sid` cookie for reuse across concurrent requests.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, Optional, Tuple

POC_CACHE_PATH = Path(tempfile.gettempdir()) / "apify_wechat_poc_cache.json"
POC_LOCK_PATH = Path(tempfile.gettempdir()) / "apify_wechat_poc_cache.lock"
POC_CACHE_TTL_SEC = 48 * 3600


def load_cached_poc_session(cache_path: Path = POC_CACHE_PATH) -> Dict[str, Any]:
    """Load cached verified `poc_sid` session cookies if still fresh."""
    try:
        if not cache_path.exists():
            return {}
        data = json.loads(cache_path.read_text(encoding="utf-8", errors="ignore"))
        if not isinstance(data, dict):
            return {}
        cookies = data.get("cookies") or {}
        verified_at = float(data.get("verified_at") or 0)
        if not cookies.get("poc_sid"):
            return {}
        if verified_at > 0 and (time.time() - verified_at) > POC_CACHE_TTL_SEC:
            return {}
        return data
    except Exception:
        return {}


def save_cached_poc_session(
    cookies: Dict[str, str],
    user_agent: str,
    cache_path: Path = POC_CACHE_PATH,
) -> None:
    """Atomically persist verified WeChat `poc_sid` session cookies."""
    if not cookies or not cookies.get("poc_sid"):
        return
    payload = {
        "cookies": cookies,
        "user_agent": user_agent,
        "verified_at": time.time(),
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=cache_path.parent,
        prefix=".poc_cache_",
        suffix=".tmp",
        delete=False,
    ) as f:
        tmp_path = Path(f.name)
        json.dump(payload, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, cache_path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _calc_tcaptcha_drag_dx(
    bg_bgr: Any, sprite_rgba: Any, dom_info: Dict[str, Any]
) -> Optional[Tuple[float, Dict[str, Any], float]]:
    """Compute horizontal drag distance (CSS px) using OpenCV template + Canny edge matching."""
    import cv2
    import numpy as np

    if bg_bgr is None or sprite_rgba is None:
        return None
    bg_rect = dom_info.get("bgRect")
    if not bg_rect or not bg_rect.get("width"):
        return None

    bg_h, bg_w = bg_bgr.shape[:2]
    sp_h, sp_w = sprite_rgba.shape[:2]
    scale = bg_w / float(bg_rect["width"])

    piece_it: Optional[Dict[str, Any]] = None
    slider_it: Optional[Dict[str, Any]] = None
    for it in dom_info.get("fgItems") or []:
        cls_name = str(it.get("cls") or "")
        bg_img = str(it.get("bgImg") or "")
        rect = it.get("rect") or {}
        if "tc-slider-normal" in cls_name:
            slider_it = it
        elif "url(" in bg_img and float(rect.get("height") or 0) > 30:
            piece_it = it

    if not piece_it or not slider_it:
        return None

    m_size = re.findall(r"[-+]?\d*\.?\d+", str(piece_it.get("bgSize") or ""))
    m_pos = re.findall(r"[-+]?\d*\.?\d+", str(piece_it.get("bgPos") or ""))
    m_left = re.search(r"left:\s*([-+]?\d*\.?\d+)px", str(piece_it.get("style") or ""))
    m_top = re.search(r"top:\s*([-+]?\d*\.?\d+)px", str(piece_it.get("style") or ""))
    if len(m_size) < 2 or len(m_pos) < 2 or not m_left or not m_top:
        return None

    scale_sp_x = sp_w / float(m_size[0])
    scale_sp_y = sp_h / float(m_size[1])
    sx = int(round(abs(float(m_pos[0])) * scale_sp_x))
    sy = int(round(abs(float(m_pos[1])) * scale_sp_y))
    p_rect_w = float(piece_it["rect"]["width"])
    p_rect_h = float(piece_it["rect"]["height"])
    sw = int(round(p_rect_w * scale_sp_x))
    sh = int(round(p_rect_h * scale_sp_y))

    piece_crop = sprite_rgba[max(0, sy) : min(sp_h, sy + sh), max(0, sx) : min(sp_w, sx + sw)]
    if piece_crop.size == 0 or piece_crop.shape[2] < 4:
        return None

    pw = max(16, int(round(p_rect_w * scale)))
    ph = max(16, int(round(p_rect_h * scale)))
    piece_rs = cv2.resize(piece_crop, (pw, ph))

    init_left = float(m_left.group(1))
    init_top = float(m_top.group(1))
    py = int(round(init_top * scale))
    band = bg_bgr[max(0, py - 6) : min(bg_h, py + ph + 6), :]
    start_px = int(round((init_left + p_rect_w * 0.7) * scale))
    if band.shape[0] < ph or band.shape[1] - start_px <= pw:
        return None

    alpha_inner = cv2.erode(
        (piece_rs[:, :, 3] > 200).astype(np.uint8) * 255,
        np.ones((7, 7), np.uint8),
    )
    res_tex = cv2.matchTemplate(
        band[:, start_px:],
        piece_rs[:, :, :3],
        cv2.TM_CCOEFF_NORMED,
        mask=alpha_inner,
    )
    res_tex = np.nan_to_num(res_tex, nan=-1.0, posinf=-1.0, neginf=-1.0)

    p_outline = cv2.Canny((piece_rs[:, :, 3] > 128).astype(np.uint8) * 255, 80, 160)
    p_outline = cv2.dilate(p_outline, np.ones((3, 3), np.uint8))
    b_gray = cv2.cvtColor(band[:, start_px:], cv2.COLOR_BGR2GRAY)
    b_grad = cv2.Canny(b_gray, 50, 140)
    res_out = cv2.matchTemplate(b_grad, p_outline, cv2.TM_CCOEFF_NORMED)

    score = res_tex * 0.7 + res_out * 0.3
    _, max_val, _, max_loc = cv2.minMaxLoc(score)
    target_left = (start_px + max_loc[0]) / scale
    return (target_left - init_left), slider_it, float(max_val)


def run_playwright_solver(
    target_url: str,
    *,
    headless: bool = False,
    proxy_url: str = "",
) -> Dict[str, Any]:
    """Launch Playwright Chromium to solve WeChat's slider challenge and capture `poc_sid`."""
    result: Dict[str, Any] = {
        "ok": False,
        "cookies": {},
        "user_agent": "",
        "final_url": target_url,
        "html": "",
    }
    try:
        import cv2
        import numpy as np
        from playwright.sync_api import sync_playwright
    except ImportError:
        return result

    proxy_srv = (
        proxy_url
        or os.environ.get("https_proxy")
        or os.environ.get("HTTPS_PROXY")
        or os.environ.get("http_proxy")
        or os.environ.get("HTTP_PROXY")
        or ""
    ).strip()

    with sync_playwright() as p:
        launch_kwargs: Dict[str, Any] = {
            "headless": headless,
            "args": [
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--ignore-certificate-errors",
            ],
        }
        if proxy_srv:
            launch_kwargs["proxy"] = {"server": proxy_srv}

        browser = None
        for ch in ("chrome", None):
            try:
                kw = dict(launch_kwargs)
                if ch:
                    kw["channel"] = ch
                browser = p.chromium.launch(**kw)
                break
            except Exception:
                continue
        if browser is None:
            return result

        try:
            ctx = browser.new_context(
                ignore_https_errors=True,
                viewport={"width": 1280, "height": 800},
            )
            page = ctx.new_page()
            if headless:
                page.add_init_script(
                    "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
                )
            real_ua = page.evaluate("() => navigator.userAgent")
            result["user_agent"] = real_ua

            cap_imgs: Dict[str, Any] = {}
            verify_state: Dict[str, str] = {"code": ""}

            def _on_response(res: Any) -> None:
                if "cap_union_new_getcapbysig" in res.url and res.status == 200:
                    try:
                        raw = res.body()
                        if "img_index=1" in res.url:
                            cap_imgs["bg"] = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
                        elif "img_index=0" in res.url:
                            cap_imgs["sprite"] = cv2.imdecode(
                                np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED
                            )
                    except Exception:
                        pass
                elif "cap_union_new_verify" in res.url and res.status == 200:
                    try:
                        m_ec = re.search(r'"errorCode"\s*:\s*"(\d+)"', res.text())
                        if m_ec:
                            verify_state["code"] = m_ec.group(1)
                    except Exception:
                        pass

            page.on("response", _on_response)
            page.goto(target_url, wait_until="networkidle", timeout=25000)

            has_verify_btn = False
            try:
                btn = page.locator("#js_verify")
                has_verify_btn = btn.count() > 0 and btn.first.is_visible()
            except Exception:
                has_verify_btn = False

            if has_verify_btn:
                page.locator("#js_verify").first.click(timeout=5000)
                for _ in range(6):
                    for _ in range(25):
                        page.wait_for_timeout(250)
                        try:
                            if "wappoc_appmsgcaptcha" not in page.url:
                                break
                        except Exception:
                            pass
                        if "bg" in cap_imgs and "sprite" in cap_imgs:
                            break

                    try:
                        if "wappoc_appmsgcaptcha" not in page.url:
                            break
                    except Exception:
                        pass

                    drag_frame = next((f for f in page.frames if "drag_ele" in f.url), None)
                    if not drag_frame or "bg" not in cap_imgs or "sprite" not in cap_imgs:
                        continue

                    page.wait_for_timeout(450)
                    try:
                        frame_box = page.evaluate(
                            """() => {
                                const el = document.querySelector("iframe#tcaptcha_iframe_dy");
                                return el ? el.getBoundingClientRect() : null;
                            }"""
                        )
                        dom_info = drag_frame.evaluate(
                            """() => {
                                const bg = document.querySelector("#slideBg");
                                const fg = Array.from(document.querySelectorAll(".tc-fg-item"));
                                return {
                                    bgRect: bg ? bg.getBoundingClientRect() : null,
                                    fgItems: fg.map(el => ({
                                        cls: el.className,
                                        style: el.getAttribute("style") || "",
                                        bgImg: getComputedStyle(el).backgroundImage,
                                        bgSize: getComputedStyle(el).backgroundSize,
                                        bgPos: getComputedStyle(el).backgroundPosition,
                                        rect: el.getBoundingClientRect()
                                    }))
                                };
                            }"""
                        )
                    except Exception:
                        continue

                    if not frame_box:
                        continue
                    sol = _calc_tcaptcha_drag_dx(cap_imgs.get("bg"), cap_imgs.get("sprite"), dom_info)
                    cap_imgs.clear()
                    if not sol:
                        continue

                    dx, s_it, _ = sol
                    sx = frame_box["x"] + s_it["rect"]["x"] + s_it["rect"]["width"] / 2 + random.uniform(-3.0, 3.0)
                    sy = frame_box["y"] + s_it["rect"]["y"] + s_it["rect"]["height"] / 2 + random.uniform(-2.0, 2.0)

                    page.mouse.move(sx - 60, sy - 40, steps=6)
                    time.sleep(random.uniform(0.08, 0.15))
                    page.mouse.move(sx, sy, steps=8)
                    time.sleep(random.uniform(0.12, 0.22))
                    page.mouse.down()
                    time.sleep(random.uniform(0.08, 0.14))

                    overshoot = random.uniform(1.5, 3.0)
                    total_steps = random.randint(26, 36)
                    for i in range(1, total_steps + 1):
                        t = i / total_steps
                        ease = 1.0 - (1.0 - t) ** 3
                        cx = sx + (dx + overshoot) * ease
                        cy = sy + float(np.sin(t * np.pi)) * random.uniform(-2.0, 2.0)
                        page.mouse.move(cx, cy)
                        time.sleep(random.uniform(0.012, 0.025))

                    time.sleep(random.uniform(0.06, 0.12))
                    for i in range(1, 5):
                        cx = sx + dx + overshoot * (1.0 - i / 4.0)
                        page.mouse.move(cx, sy + random.uniform(-0.4, 0.4))
                        time.sleep(random.uniform(0.02, 0.04))
                    time.sleep(random.uniform(0.10, 0.18))
                    verify_state["code"] = ""
                    page.mouse.up()

                    for _ in range(20):
                        try:
                            page.wait_for_timeout(200)
                            if verify_state["code"] or "wappoc_appmsgcaptcha" not in page.url:
                                break
                        except Exception:
                            time.sleep(0.2)

                    if verify_state["code"] and verify_state["code"] != "0":
                        continue

                    passed = False
                    for _ in range(30):
                        try:
                            page.wait_for_timeout(350)
                            cur_url = page.url
                            if "wappoc_appmsgcaptcha" not in cur_url:
                                if page.locator("#js_content, .weui-msg__title").count() > 0:
                                    passed = True
                                    break
                        except Exception:
                            time.sleep(0.35)
                    if passed:
                        break

            try:
                page.wait_for_load_state("domcontentloaded", timeout=10000)
            except Exception:
                pass

            final_url = page.url
            html_content = page.content()
            wx_cookies = {
                ck["name"]: ck["value"]
                for ck in ctx.cookies()
                if "weixin.qq.com" in str(ck.get("domain") or "") and ck.get("name") and ck.get("value")
            }
            if "wappoc_appmsgcaptcha" not in final_url and wx_cookies.get("poc_sid"):
                result["ok"] = True
                result["cookies"] = wx_cookies
                result["final_url"] = final_url
                result["html"] = html_content
                save_cached_poc_session(wx_cookies, real_ua)
        finally:
            browser.close()

    return result


def ensure_verified_wechat_poc_session(
    mp_url: str,
    *,
    failed_poc_sid: str = "",
    timeout_sec: int = 75,
    proxy_url: str = "",
) -> Dict[str, Any]:
    """Thread/process-safe helper to obtain or refresh a verified WeChat `poc_sid` session."""
    POC_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(POC_LOCK_PATH, "a+", encoding="utf-8") as lock_f:
        fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
        try:
            cached = load_cached_poc_session()
            cached_sid = str((cached.get("cookies") or {}).get("poc_sid") or "")
            if cached_sid and cached_sid != failed_poc_sid:
                return {
                    "ok": True,
                    "cookies": cached["cookies"],
                    "user_agent": cached.get("user_agent") or "",
                    "html": "",
                    "final_url": mp_url,
                    "from_cache": True,
                }

            print(
                "[wechat-scraper] WeChat wappoc_appmsgcaptcha detected; launching Playwright solver...",
                file=sys.stderr,
            )
            xvfb_bin = shutil.which("xvfb-run")
            script_path = str(Path(__file__).resolve())
            with tempfile.NamedTemporaryFile(
                mode="w+",
                encoding="utf-8",
                suffix=".json",
                prefix="wx_poc_out_",
                delete=False,
            ) as out_f:
                out_json_path = Path(out_f.name)

            try:
                base_cmd = [
                    sys.executable,
                    script_path,
                    "--url",
                    mp_url,
                    "--output-json",
                    str(out_json_path),
                ]
                if proxy_url:
                    base_cmd.extend(["--proxy-url", proxy_url])

                if xvfb_bin:
                    cmd = [xvfb_bin, "-a", *base_cmd]
                else:
                    cmd = [*base_cmd, "--headless"]

                subprocess.run(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    timeout=timeout_sec,
                    check=False,
                )
                if out_json_path.exists() and out_json_path.stat().st_size > 0:
                    res_data = json.loads(out_json_path.read_text(encoding="utf-8", errors="ignore"))
                    if isinstance(res_data, dict) and res_data.get("ok"):
                        sid_short = str((res_data.get("cookies") or {}).get("poc_sid") or "")[:16]
                        print(
                            f"[wechat-scraper] Verified WeChat session cached (poc_sid={sid_short}...)",
                            file=sys.stderr,
                        )
                        return res_data
            except Exception as exc:
                print(f"[wechat-scraper] Solver exception: {exc}", file=sys.stderr)
            finally:
                out_json_path.unlink(missing_ok=True)
        finally:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)

    return {"ok": False, "cookies": {}, "user_agent": "", "html": "", "final_url": mp_url}


def _cli_main() -> None:
    parser = argparse.ArgumentParser(description="WeChat wappoc_appmsgcaptcha automatic solver")
    parser.add_argument("--url", required=True)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--proxy-url", default="")
    parser.add_argument("--output-json", default="")
    args = parser.parse_args()

    res = run_playwright_solver(args.url, headless=args.headless, proxy_url=args.proxy_url)
    if args.output_json:
        Path(args.output_json).write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    else:
        summary = {k: (v if k != "html" else f"<{len(v)} chars>") for k, v in res.items()}
        print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    _cli_main()
