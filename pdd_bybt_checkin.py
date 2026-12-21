#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PDD「百亿补贴会员」每日打卡领积分 + 扫码登录续期 —— 青龙面板脚本

功能（支持多账号）：
  1. 每日打卡：按账号池逐个执行；GET 会员页读 SSR 状态，POST manual_sign 领积分（幂等），账号间随机间隔；
  2. 扫码登录：--login 生成 PDD 官方「扫码登录」二维码，App 扫一扫确认后换取新 Cookie 并落盘；
     --login-count N（或 PDD_BYBT_LOGIN_COUNT=N）可连续扫码登录 N 个账号，逐个写入账号池；
  3. 自动续登：某个账号 Cookie 失效（接口 424 / error_code 40001）时，仅对该账号拉起扫码登录续期，
     不影响其他账号；扫码后写回 Cookie 文件并继续打卡。

依赖：
  - 日常打卡：仅 Python 标准库
  - 扫码登录：需要 segno（pip3 install segno），用于生成二维码 PNG 与终端/日志二维码；
    没装 segno 时仍会打印扫码链接，可用任意二维码工具编码

环境变量：
  PDD_BYBT_COOKIE        可选。初始 Cookie（多账号：换行或 @@ 分隔）；与 Cookie 文件合并，文件里的新 Cookie 优先
  PDD_BYBT_COOKIE_FILE   可选。Cookie 文件路径，默认 <脚本目录>/pdd_bybt_cookie.txt（每行一个账号，扫码登录后自动写入/更新）
  PDD_BYBT_AUTO_LOGIN    可选。默认 1：Cookie 失效自动拉起扫码登录等待扫码；设 0 关闭
  PDD_BYBT_LOGIN_TIMEOUT 单个账号扫码等待秒数，默认 180
  PDD_BYBT_LOGIN_COUNT   可选。--login 连续扫码登录的账号个数，默认 1
  PDD_BYBT_QR_PNG        登录二维码 PNG 输出路径，默认 <脚本目录>/pdd_login_qr.png
  PDD_BYBT_PANEL_URL     可选。青龙面板外部地址（如 http://<面板IP>:5700），用于日志打印可点击的网页扫码地址
  PDD_BYBT_STATIC_DIR    可选。青龙静态资源目录，默认自动检测 /ql/static/dist（nginx root）；存在且可写时生成免鉴权扫码页
  PDD_BYBT_DRY_RUN       1 = 只查状态，不调用打卡接口
  PDD_BYBT_FORCE         1 = 已打卡也强制 POST 一次（联调）

命令行：
  python3 pdd_bybt_checkin.py               # 多账号逐个打卡（失效自动拉起扫码）
  python3 pdd_bybt_checkin.py --login       # 扫码登录 1 个账号并更新 Cookie，然后打卡
  python3 ... --login --login-count 3    # 连续扫码登录 3 个账号（每扫一个自动写入账号池，扫码前在 App 切到对应账号）
  python3 ... --list                     # 查看账号池（UID 脱敏）
  python3 ... --no-auto-login / --dry-run / --force
"""

import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

MEMBER_URL = (
    "https://m.pinduoduo.net/tandy_vase.html?__rp_name=xbrand_points_landing"
    "&_pdd_fs=1&_pdd_tc=ffffff&_pdd_sbs=1&access_from=home&_x_sbsy_ent_src=icon"
)
SIGN_API = "https://api.pinduoduo.com/api/brand-burberry/bybt_point/manual_sign"
LOGIN_API = "https://mobile.yangkeduo.com/proxy/api"

# PDD App WebView UA（打卡接口需要）
UA = (
    "android Mozilla/5.0 (Linux; Android 9; V2307A Build/PQ3A.190605.06171036; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/91.0.4472.114 Mobile Safari/537.36  "
    "phh_android_version/8.36.0 phh_android_build/45dd5af77797a06fd181c4dd1b3b958d0f908bd2 "
    "phh_android_channel/xm pversion/0"
)
WEB_UA = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
)
LOGIN_HEADERS = {
    "Content-Type": "application/json;charset=UTF-8",
    "User-Agent": WEB_UA,
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://mobile.yangkeduo.com",
    "Referer": "https://mobile.yangkeduo.com/login.html",
    "pdduid": "0",
}
QR_POLL_INTERVAL = 2.0

# sevenSignItemList[].status 枚举（来自页面 JS）
DAY_STATUS = {0: "可打卡", 1: "已打卡", 2: "待打卡", 3: "明日可打卡", 4: "未打卡"}


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def mask(uid):
    uid = str(uid or "?")
    if len(uid) <= 7:
        return uid[:2] + "***"
    return uid[:4] + "****" + uid[-3:]


def parse_cookie(raw):
    """兼容浏览器格式(k=v; k=v)与抓包格式(k=v, k=v)。"""
    ck = {}
    for part in re.split(r"[;,]", raw or ""):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, v = part.split("=", 1)
        ck[k.strip()] = v.strip()
    return ck


def dump_cookie(ck):
    return "; ".join(f"{k}={v}" for k, v in ck.items())


def http_open(req, timeout=25):
    """返回 (status, text, headers)；网络异常时 status=0。"""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace"), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), e.headers
    except Exception as e:  # noqa: BLE001
        return 0, f"REQUEST_ERROR {e!r}", None


def post_json(url, body, headers, timeout=30):
    data = json.dumps(body, separators=(",", ":")).encode()
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    return http_open(req, timeout=timeout)


# ---------------------------------------------------------------------------
# 会员页 SSR 状态（只有 App 内抓的 Cookie 能读到；扫码登录的 Web Cookie 读不到，属正常）
# ---------------------------------------------------------------------------
def fetch_state(cookie, uid):
    url = MEMBER_URL + (f"&pdduid={uid}" if uid else "")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Cookie": cookie,
            "X-Requested-With": "com.xunmeng.pinduoduo",
            "Referer": "https://m.pinduoduo.net/",
        },
    )
    status, html, _ = http_open(req)
    if status != 200:
        return None, f"GET 会员页失败 HTTP {status}: {html[:100]}"
    idx = html.find('"signIn":')
    if idx < 0:
        return None, None
    try:
        sign_in, _ = json.JSONDecoder().raw_decode(html, idx + len('"signIn":'))
    except Exception as e:  # noqa: BLE001
        return None, f"解析 signIn 失败: {e!r}"
    m = re.search(r'"scrollPointStr":"(\d+)"', html) or re.search(r'"point":(\d+)', html)
    point = int(m.group(1)) if m else None
    today = None
    for item in sign_in.get("sevenSignItemList") or []:
        if item.get("todayItem"):
            today = item
            break
    return {"sign_in": sign_in, "today": today, "point": point}, None


# ---------------------------------------------------------------------------
# 打卡接口（幂等：已打卡会返回「今日已打卡」；失效返回 HTTP 424 / error_code 40001）
# ---------------------------------------------------------------------------
def manual_sign(ck, uid):
    cookie = dump_cookie(ck)
    token = ck.get("PDDAccessToken", "")
    url = SIGN_API + (f"?pdduid={uid}" if uid else "")
    body = json.dumps({"is_draw": False}, separators=(",", ":")).encode()
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json;charset=UTF-8",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "User-Agent": UA,
            "Cookie": cookie,
            "Origin": "https://m.pinduoduo.net",
            "Referer": MEMBER_URL,
            "p-mode": "1",
            "AccessToken": token,
            "X-Requested-With": "com.xunmeng.pinduoduo",
        },
    )
    status, text, _ = http_open(req)
    if status == 0:
        return {"ok": False, "auth_invalid": False, "msg": f"打卡接口网络失败：{text}"}
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001
        data = None
    ec = data.get("error_code") if isinstance(data, dict) else None
    if status == 424 or ec == 40001:
        return {"ok": False, "auth_invalid": True, "msg": f"Cookie 已失效（HTTP {status} / error_code={ec}）"}
    if status != 200:
        return {"ok": False, "auth_invalid": False, "msg": f"打卡接口异常 HTTP {status}: {text[:150]}"}
    if not isinstance(data, dict) or not data.get("success"):
        err = ""
        if isinstance(data, dict):
            err = data.get("error_msg") or data.get("error_code") or ""
        return {"ok": False, "auth_invalid": False, "msg": f"打卡接口返回失败: {str(err or text[:120])[:150]}"}
    res = data.get("result") or {}
    toast = res.get("toast") or ""
    sign_result = res.get("sign_result")
    if "系统繁忙" in toast or "稍后" in toast:
        return {
            "ok": False,
            "auth_invalid": False,
            "msg": f"接口返回「{toast}」（sign_result={sign_result}），可能触发风控/频率限制，稍后再试",
        }
    if "已打卡" in toast:
        return {"ok": True, "auth_invalid": False, "already": True,
                "msg": f"今日已打卡（幂等）: {toast}"}
    return {
        "ok": True,
        "auth_invalid": False,
        "already": False,
        "msg": f"打卡成功: toast=「{toast}」 sign_result={sign_result} sign_in_status={res.get('sign_in_status')}",
    }


# ---------------------------------------------------------------------------
# 扫码登录：query_qr_code → check_qr_code 轮询 → auth/ticket 换 Cookie
# 实测（2026-12-19）：这几个接口 anti_content 传空即可通过
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# 网页扫码页：青龙容器里有 /ql/static（面板静态目录，免鉴权访问）。
# 日志里的字符二维码在网页日志字体下经常扫不出，所以额外把 PNG 复制过去并生成一个
# 大图 HTML 页，日志打印 http://面板地址/pdd_bybt_login_qr.html，浏览器打开即可扫码。
# 登录结束（成功/超时）后由 finally 自动删除，避免二维码凭证残留。
# ---------------------------------------------------------------------------
QR_WEB_PNG = "pdd_bybt_login_qr.png"
QR_WEB_HTML = "pdd_bybt_login_qr.html"
QR_WEB_HTML_TPL = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PDD 扫码登录</title>
<style>
body{margin:0;padding:22px 14px;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6f8;color:#222;text-align:center}
.card{max-width:460px;margin:0 auto;background:#fff;border-radius:14px;padding:18px 16px 24px;box-shadow:0 4px 18px rgba(0,0,0,.08)}
h1{font-size:18px;margin:4px 0 14px}
img{width:100%;max-width:340px;height:auto;image-rendering:pixelated;border:1px solid #eee;border-radius:8px;background:#fff}
p{font-size:14px;line-height:1.7;color:#555;margin:10px 0}
.big{color:#e02e24;font-weight:600}
.count{font-size:15px;color:#333}
</style></head>
<body><div class="card">
<h1>PDD · 百亿补贴会员扫码登录</h1>
<img src="pdd_bybt_login_qr.png?t=__TS__" alt="登录二维码">
<p>用手机 <span class="big">PDD App → 扫一扫</span> 扫这个码，<br>并在手机上点「确认登录」</p>
<p class="count">剩余有效时间：<span id="cd">__TIMEOUT__</span> 秒<br>扫码确认后本页可直接关闭</p>
</div>
<script>
var left=__TIMEOUT__;var el=document.getElementById('cd');
function tick(){if(left<=0){el.textContent='0（已过期，请重新运行扫码登录任务）';return;}el.textContent=left;left--;setTimeout(tick,1000);}
tick();
</script></body></html>
"""


def _static_dir():
    env = os.environ.get("PDD_BYBT_STATIC_DIR")
    if env:
        return env
    # 青龙 nginx root 是 /ql/static/dist（express 静态目录为其上级 /ql/static）
    for cand in ("/ql/static/dist", "/ql/static"):
        if os.path.isdir(cand):
            return cand
    return ""


def _setup_web_qr(qr_png, timeout):
    """尝试把二维码发布到青龙静态目录；返回 (需清理文件列表, 网页 URL 或 None)。"""
    static_dir = _static_dir()
    if not static_dir or not os.path.isdir(static_dir) or not os.path.isfile(qr_png):
        return [], None
    png_dst = os.path.join(static_dir, QR_WEB_PNG)
    html_dst = os.path.join(static_dir, QR_WEB_HTML)
    try:
        with open(qr_png, "rb") as f:
            png_bytes = f.read()
        with open(png_dst, "wb") as f:
            f.write(png_bytes)
        html = (QR_WEB_HTML_TPL.replace("__TS__", str(int(time.time())))
                .replace("__TIMEOUT__", str(int(timeout))))
        with open(html_dst, "w", encoding="utf-8") as f:
            f.write(html)
    except Exception:  # noqa: BLE001
        return [], None
    panel = (os.environ.get("PDD_BYBT_PANEL_URL") or "").strip().rstrip("/")
    return [png_dst, html_dst], (f"{panel}/{QR_WEB_HTML}" if panel else "/" + QR_WEB_HTML)


def _cleanup_files(paths):
    for p in paths or []:
        try:
            os.remove(p)
        except OSError:
            pass


def qr_login(timeout=None, png_path=None):
    if timeout is None:
        try:
            timeout = int(os.environ.get("PDD_BYBT_LOGIN_TIMEOUT") or 180)
        except ValueError:
            timeout = 180
    status, text, _ = post_json(
        LOGIN_API + "/api/cupid/query_qr_code?pdduid=0",
        {"pdd_biz_scene": "AUTH_LOGIN", "scene_data": {"app_id": 512}},
        LOGIN_HEADERS,
    )
    if status != 200:
        raise RuntimeError(f"获取登录二维码失败 HTTP {status}: {text[:150]}")
    try:
        j = json.loads(text)
    except Exception:  # noqa: BLE001
        raise RuntimeError(f"获取登录二维码返回异常: {text[:150]}")
    if not j.get("result") or not j.get("secret_key") or not j.get("data"):
        raise RuntimeError(f"获取登录二维码失败: {text[:200]}")
    sk, data = j["secret_key"], j["data"]

    qr_png = png_path or os.environ.get("PDD_BYBT_QR_PNG") or os.path.join(SCRIPT_DIR, "pdd_login_qr.png")
    qr_ready = False
    try:
        import segno  # type: ignore

        qr = segno.make(data, error="m")
        try:
            qr.save(qr_png, scale=8, border=3)
            qr_ready = True
            log(f"登录二维码图片已保存：{qr_png}")
        except Exception as e:  # noqa: BLE001
            log(f"二维码 PNG 保存失败：{e}")
    except ImportError:
        qr = None
        log("未安装 segno，无法生成二维码图片；请执行 pip3 install segno")

    web_cleanup, web_url = _setup_web_qr(qr_png, timeout) if qr_ready else ([], None)
    if web_url:
        log(f"👉 网页扫码（推荐，字符二维码扫不出时用这个）：{web_url}")
    log(f"扫码链接（一次性凭证，{timeout}s 内有效）：{data}")

    try:
        if qr is not None:
            try:
                # 非 compact 全块字符版，在等宽日志里比半块字符更容易被扫出来
                qr.terminal(compact=False, out=sys.stdout, border=2)
                print("", flush=True)
            except Exception:  # noqa: BLE001
                pass

        ticket = None
        t0 = time.time()
        last_note = -1
        while time.time() - t0 < timeout:
            try:
                st, tx, _ = post_json(
                    LOGIN_API + "/api/cupid/login/check_qr_code?pdduid=0",
                    {"secret_key": sk, "pdd_biz_scene": "AUTH_LOGIN"},
                    LOGIN_HEADERS,
                    timeout=35,
                )
                j = json.loads(tx) if tx.lstrip().startswith("{") else {}
            except Exception as e:  # noqa: BLE001
                j = {"error_code": "EXC", "error_msg": repr(e)}
            if j.get("ticket"):
                ticket = j["ticket"]
                break
            ec = j.get("error_code")
            if ec not in (60022, 0, None):  # 60022 = 二维码无更新（未扫码/未确认）
                msg = str(j.get("error_msg") or "")
                if any(k in msg for k in ("过期", "失效", "超时")):
                    raise RuntimeError(f"登录二维码已过期/失效（error_code={ec} {msg}），请重新运行")
                log(f"轮询返回：error_code={ec} {msg[:80]}")
            waited = int(time.time() - t0)
            if waited // 30 != last_note // 30:
                last_note = waited
                log(f"等待扫码中…已等待 {waited}s（超时 {timeout}s）")
            time.sleep(QR_POLL_INTERVAL)
        if not ticket:
            raise TimeoutError(f"扫码超时（{timeout}s 内未在 PDD App 确认登录）")

        st, tx, hdrs = post_json(
            LOGIN_API + "/api/sigerus/auth/ticket?pdduid=0",
            {"ticket": ticket, "secret_key": sk, "add_cookie": True, "anti_content": ""},
            LOGIN_HEADERS,
            timeout=35,
        )
        if st != 200:
            raise RuntimeError(f"换取登录态失败 HTTP {st}: {tx[:150]}")
        try:
            j = json.loads(tx)
        except Exception:  # noqa: BLE001
            raise RuntimeError(f"换取登录态返回异常: {tx[:150]}")
        token, uid, uin = j.get("token"), j.get("uid"), j.get("uin")
        if not token or not uid:
            raise RuntimeError(f"换取登录态失败: {tx[:200]}")
        api_uid = ""
        try:
            for sc in (hdrs.get_all("Set-Cookie") or []) if hdrs else []:
                k, _, v = sc.split(";", 1)[0].partition("=")
                if k.strip() == "api_uid":
                    api_uid = v.strip()
        except Exception:  # noqa: BLE001
            pass
        ck = {"pdd_user_id": str(uid), "PDDAccessToken": token, "pdd_user_uin": str(uin or "")}
        if api_uid:
            ck["api_uid"] = api_uid
        log(f"扫码登录成功：账号 {mask(uid)}，已拿到新的 PDDAccessToken")
        return ck
    finally:
        _cleanup_files(web_cleanup)


# ---------------------------------------------------------------------------
# Cookie 账号池：环境变量 + 本地文件（扫码登录自动写入，按账号去重覆盖）
# ---------------------------------------------------------------------------
def cookie_file_path():
    return os.environ.get("PDD_BYBT_COOKIE_FILE") or os.path.join(SCRIPT_DIR, "pdd_bybt_cookie.txt")


def _split_accounts(raw):
    return [x.strip() for x in re.split(r"[\r\n]+|@@", raw or "") if x.strip()]


def load_accounts():
    merged, order = {}, []

    def add(c):
        ck = parse_cookie(c)
        if not ck.get("PDDAccessToken"):
            return
        key = ck.get("pdd_user_id") or ("raw:" + c[:24] + str(len(c)))
        if key not in merged:
            order.append(key)
        merged[key] = c

    env_list = _split_accounts(os.environ.get("PDD_BYBT_COOKIE", ""))
    for c in env_list:
        add(c)
    fp = cookie_file_path()
    file_list = []
    if os.path.isfile(fp):
        for line in open(fp, encoding="utf-8", errors="replace"):
            line = line.strip()
            if line and not line.startswith("#"):
                file_list.append(line)
                add(line)
    return [merged[k] for k in order], {"env": len(env_list), "file": len(file_list), "path": fp}


def save_cookie(ck):
    fp = cookie_file_path()
    lines = []
    if os.path.isfile(fp):
        for line in open(fp, encoding="utf-8", errors="replace"):
            line = line.strip()
            if line and not line.startswith("#"):
                lines.append(line)
    uid = str(ck.get("pdd_user_id", ""))
    s = dump_cookie(ck)
    for i, l in enumerate(lines):
        if parse_cookie(l).get("pdd_user_id") == uid:
            lines[i] = s
            break
    else:
        lines.append(s)
    with open(fp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    try:
        os.chmod(fp, 0o600)
    except Exception:  # noqa: BLE001
        pass
    return fp


# ---------------------------------------------------------------------------
# 单账号流程
# ---------------------------------------------------------------------------
def check_account(cookie_str, dry_run=False, force=False):
    ck = parse_cookie(cookie_str)
    uid = ck.get("pdd_user_id", "")
    tag = f"[账号 {mask(uid)}]"
    if not ck.get("PDDAccessToken"):
        log(f"{tag} Cookie 缺少 PDDAccessToken")
        return {"status": "auth_invalid"}

    try:
        state, err = fetch_state(dump_cookie(ck), uid)
    except Exception as e:  # noqa: BLE001
        state, err = None, repr(e)
    if state:
        sign_in, today, point = state["sign_in"], state["today"], state["point"]
        if today is not None:
            sc = today.get("status")
            desc = f"今日={today.get('title')} {DAY_STATUS.get(sc, str(sc))}（status={sc}）"
        else:
            sc = None
            desc = f"signInStatus={sign_in.get('signInStatus')}"
        log(f"{tag} 页面状态：{desc}，积分 {point}")
        already = (sc == 1) or (sc != 0 and sign_in.get("signInStatus") == 2)
        if already and not force:
            log(f"{tag} 今日已打卡，跳过")
            return {"status": "ok"}
    elif err:
        log(f"{tag} 页面状态读取失败（忽略，继续走接口校验）：{err}")
    else:
        log(f"{tag} 页面 SSR 未识别到登录态（Cookie 可能失效，或该 Cookie 仅能调接口），改由打卡接口校验")
        if "--login" in sys.argv or os.environ.get("PDD_BYBT_FORCE") == "1":
            log(f"{tag} 提示：页面无法确认今日是否已打卡，将直接调用打卡接口（已打卡会幂等返回）")

    if dry_run:
        log(f"{tag} dry-run：不调用打卡接口")
        return {"status": "ok"}

    r = manual_sign(ck, uid)
    log(f"{tag} {r['msg']}")
    if r.get("auth_invalid"):
        return {"status": "auth_invalid"}
    if not r.get("ok"):
        return {"status": "fail"}

    if state is not None:  # 只有 SSR 可读时才回查积分
        time.sleep(1.2)
        s2, _ = fetch_state(dump_cookie(ck), uid)
        if s2:
            t2 = s2["today"] or {}
            log(f"{tag} 回查：今日状态={DAY_STATUS.get(t2.get('status'), t2.get('status'))}，"
                f"积分 {state['point']} -> {s2['point']}")
    return {"status": "ok", "already": r.get("already")}


def do_login_and_save(reason=None, expect_uid=None):
    if reason:
        log(reason)
    log("===== 启动扫码登录：请用 PDD App「扫一扫」扫描下方二维码 / 查看图片 =====")
    ck = qr_login()
    fp = save_cookie(ck)
    new_uid = str(ck.get("pdd_user_id", ""))
    try:
        total = len(load_accounts()[0])
    except Exception:  # noqa: BLE001
        total = "?"
    log(f"新 Cookie 已写入：{fp}（账号 {mask(new_uid)}，账号池现有 {total} 个账号）")
    if expect_uid and str(expect_uid) != new_uid:
        log(f"注意：本次扫码的账号 {mask(new_uid)} 与失效账号 {mask(expect_uid)} 不一致；"
            f"新账号已入库，原失效账号 {mask(expect_uid)} 仍需用该账号的 App 重新扫码更新")
    return ck


def _login_count():
    cnt = os.environ.get("PDD_BYBT_LOGIN_COUNT", "1")
    args = sys.argv
    for i, a in enumerate(args):
        if a == "--login-count" and i + 1 < len(args):
            cnt = args[i + 1]
        elif a.startswith("--login-count="):
            cnt = a.split("=", 1)[1]
    try:
        return max(1, int(str(cnt).strip()))
    except ValueError:
        return 1


def main():
    dry_run = "--dry-run" in sys.argv or os.environ.get("PDD_BYBT_DRY_RUN") == "1"
    force = "--force" in sys.argv or os.environ.get("PDD_BYBT_FORCE") == "1"
    auto_login = os.environ.get("PDD_BYBT_AUTO_LOGIN", "1") != "0" and "--no-auto-login" not in sys.argv

    log("===== PDD 百亿补贴会员 每日打卡 =====")

    # 查看账号池
    if "--list" in sys.argv:
        accounts, info = load_accounts()
        log(f"账号池：环境变量 {info['env']} 个 / Cookie 文件 {info['file']} 个（{info['path']}），合并去重后 {len(accounts)} 个")
        for i, c in enumerate(accounts, 1):
            ck = parse_cookie(c)
            log(f"  {i}. 账号 {mask(ck.get('pdd_user_id'))}  PDDAccessToken 长度={len(ck.get('PDDAccessToken', ''))}")
        return 0

    # 手动扫码登录模式：--login [--login-count N]
    if "--login" in sys.argv:
        count = _login_count()
        new_cookies = []
        for k in range(1, count + 1):
            reason = None
            if count > 1:
                reason = f"----- 连续扫码登录：第 {k}/{count} 个账号（请在 PDD App 切换到要登录的账号后扫码） -----"
            try:
                ck = do_login_and_save(reason=reason)
                new_cookies.append(ck)
            except Exception as e:  # noqa: BLE001
                log(f"第 {k}/{count} 个账号扫码登录失败：{e}")
                break
        if not new_cookies:
            log("===== 扫码登录：全部失败 =====")
            return 2
        ok = 0
        for ck in new_cookies:
            res = check_account(dump_cookie(ck), dry_run=dry_run, force=force)
            if res["status"] == "ok":
                ok += 1
        log(f"===== 登录后打卡：成功 {ok}/{len(new_cookies)}（本次新登录 {len(new_cookies)} 个账号） =====")
        return 0 if ok == len(new_cookies) else 1

    accounts, info = load_accounts()
    if not accounts:
        log("未找到任何 Cookie：请运行 --login 扫码登录，或配置环境变量 PDD_BYBT_COOKIE")
        return 1
    log(f"账号池：环境变量 {info['env']} 个 / Cookie 文件 {info['file']} 个（{info['path']}），合并去重后 {len(accounts)} 个")

    ok_count = 0
    for i, cookie in enumerate(accounts, 1):
        log(f"---- 账号 {i}/{len(accounts)} ----")
        try:
            res = check_account(cookie, dry_run=dry_run, force=force)
            if res["status"] == "auth_invalid":
                fail_uid = parse_cookie(cookie).get("pdd_user_id", "")
                if dry_run:
                    log("Cookie 已失效（dry-run 不触发扫码登录）")
                elif auto_login:
                    try:
                        ck = do_login_and_save(
                            f"账号 {mask(fail_uid)} 的 Cookie 已失效，进入扫码登录续期…（请用该账号的 PDD App 扫码）",
                            expect_uid=fail_uid,
                        )
                        res = check_account(dump_cookie(ck), dry_run=dry_run, force=force)
                    except Exception as e:  # noqa: BLE001
                        log(f"账号 {mask(fail_uid)} 扫码续期失败或超时：{e}")
                        res = {"status": "fail"}
                else:
                    log("Cookie 已失效。请运行 --login 扫码更新，或去掉 --no-auto-login")
            if res["status"] == "ok":
                ok_count += 1
        except Exception as e:  # noqa: BLE001
            log(f"[账号 {i}] 异常：{e!r}")
        if i < len(accounts):
            time.sleep(random.uniform(2, 5))

    log(f"===== 完成：成功 {ok_count}/{len(accounts)} =====")
    return 0 if ok_count == len(accounts) else 1


if __name__ == "__main__":
    sys.exit(main())
