# pdd-bybt-checkin

PDD「百亿补贴会员」每日打卡领积分，支持**多账号**、**官方扫码登录**、**Cookie 失效自动续登**，可直接部署在青龙面板（QingLong）或本地 Python 运行。

> 仅用于个人学习与自动化实践；请遵守平台服务协议，合理使用。接口可能随平台更新而变化。

> 仓库地址：GitHub <https://github.com/fadetube/pdd-bybt-checkin> ｜ Gitee <https://gitee.com/FadeTube/pdd-bybt-checkin>

## 功能特性

- **每日自动打卡**：读取会员页 SSR 状态 + 调用 `manual_sign` 接口领取积分，已打卡自动跳过（幂等）
- **官方扫码登录**：`--login` 生成 PDD 官方登录二维码，手机 PDD App「扫一扫」确认即可拿到新 Cookie，无需抓包、无需账号密码
- **自动续登**：Cookie 失效（HTTP 424 / `error_code=40001`）时自动拉起扫码登录，扫码后自动续期并继续打卡
- **多账号**：账号池逐个执行（间隔随机 2~5 秒），单个账号失败不影响其他账号；支持 `--login-count N` 连续扫码登录多个账号
- **青龙友好**：在青龙日志里字符二维码扫不出时，自动在青龙静态目录生成一个免登录的**网页扫码页**并打印可点击地址，登录结束自动清理
- **零第三方依赖**：日常打卡仅用 Python 标准库；仅扫码登录需要 `segno` 生成二维码

## 工作原理

1. **查状态**：`GET https://m.pinduoduo.net/tandy_vase.html?__rp_name=xbrand_points_landing&...`
   会员页是服务端渲染（SSR），HTML 自带 `"signIn"`（本周打卡状态）和 `scrollPointStr`（当前积分）。
2. **打卡**：`POST https://api.pinduoduo.com/api/brand-burberry/bybt_point/manual_sign?pdduid=<pdd_user_id>`
   - Header：`Cookie`、`AccessToken: <PDDAccessToken>`、App WebView `User-Agent`、`Referer`、`p-mode: 1`、`X-Requested-With: com.xunmeng.pinduoduo`
   - Body：`{"is_draw":false}`
   - 幂等：今日已打卡会返回 `success:true` + `今日已打卡，明日可继续打卡`
   - Cookie 失效：返回 HTTP 424 / `{"error_code":40001}`（脚本据此触发重新登录）
3. **扫码登录**（PDD 官方 `cupid` 登录接口）：
   - `POST https://mobile.yangkeduo.com/proxy/api/api/cupid/query_qr_code?pdduid=0`
     body `{"pdd_biz_scene":"AUTH_LOGIN","scene_data":{"app_id":512}}` → 返回 `secret_key` 与二维码内容 `data`
   - 轮询 `POST .../api/cupid/login/check_qr_code?pdduid=0`（`error_code=60022` 表示二维码无更新；手机确认后返回 `ticket`）
   - `POST .../api/sigerus/auth/ticket?pdduid=0`，body `{"ticket":...,"secret_key":...,"add_cookie":true,"anti_content":""}` → 返回 `{"token","uid","uin"}` 与 `Set-Cookie`
   - 组装 Cookie：`pdd_user_id=<uid>; PDDAccessToken=<token>; pdd_user_uin=<uin>; api_uid=<api_uid>`

> 截至 2026-12-19 实测：打卡接口只校验 Cookie + `AccessToken` 请求头 + App WebView UA，**不需要 `anti-content` / `anti-token`**；扫码登录相关接口 `anti_content` 传空即可通过。若后续平台调整请自行评估或提交 Issue。

### 页面字段备忘

- `sevenSignItemList[].status`：`0`=可打卡、`1`=已打卡、`2`=待打卡、`3`=明日可打卡、`4`=未打卡
- `todayItem:true` 的项即今天；`signInStatus=2` 表示今日已打卡

## 环境要求

- Python 3.8+（仅标准库即可运行日常打卡）
- 扫码登录：`pip3 install segno`（可选；不装时会退回为只打印扫码链接）
- 青龙面板部署（可选）

## 快速开始

### 1. 获取脚本

```bash
git clone https://github.com/fadetube/pdd-bybt-checkin.git
# 或
git clone https://gitee.com/FadeTube/pdd-bybt-checkin.git
cd pdd-bybt-checkin
```

### 2. 登录（首次 / 加账号 / Cookie 过期）

```bash
pip3 install segno        # 可选，用于生成二维码
python3 pdd_bybt_checkin.py --login
```

运行后：

- 终端会打印二维码（全块字符版）和一次性扫码链接
- 二维码图片默认保存为 `./pdd_login_qr.png`（可用 `PDD_BYBT_QR_PNG` 修改）
- 用手机 **PDD App → 扫一扫** 扫二维码 → 在手机上点「确认登录」
- 成功后自动写入 `pdd_bybt_cookie.txt`（默认在脚本同目录，权限 600）并执行一次打卡

连续登录多个账号（每次扫码前先在 PDD App 切换到对应账号）：

```bash
python3 pdd_bybt_checkin.py --login --login-count 3
# 或：PDD_BYBT_LOGIN_COUNT=3 python3 pdd_bybt_checkin.py --login
```

已有可用 Cookie 的用户也可以跳过扫码，直接把 Cookie 写入 `pdd_bybt_cookie.txt`（每行一个账号）或环境变量 `PDD_BYBT_COOKIE`。

### 3. 日常运行

```bash
python3 pdd_bybt_checkin.py            # 多账号逐个打卡
python3 pdd_bybt_checkin.py --dry-run  # 只查状态，不调用打卡接口
python3 pdd_bybt_checkin.py --list     # 查看账号池（UID 脱敏）
```

## 青龙面板部署

### 1. 安装依赖（仅扫码登录需要）

青龙面板 → 依赖管理 → Python3 → 依赖名称填 `segno` → 安装；或进入容器执行 `pip3 install segno`。

### 2. 放置脚本

把 `pdd_bybt_checkin.py` 放到青龙容器的 `/ql/scripts/` 下（可建子目录，如 `/ql/scripts/myscript/`）。

- Web 面板：脚本管理 → 新建脚本/上传
- 或 `docker cp pdd_bybt_checkin.py <容器名>:/ql/scripts/`

### 3. 登录

**方式 A（推荐）**：在青龙新建一个手动任务

- 任务名称：`PDD 扫码登录`
- 命令：`task pdd_bybt_checkin.py -- --login`（如果放在子目录，写 `task myscript/pdd_bybt_checkin.py -- --login`）
- 定时规则：随便填一个远未来时间（如 `0 0 1 1 *`），保存后手动点「运行」

查看该任务日志：

- 日志会打印终端二维码、一次性扫码链接，以及（若检测到青龙静态目录）一个可点击的**网页扫码地址**：
  `http://<面板地址>/pdd_bybt_login_qr.html`
- 用浏览器打开该地址，页面展示大图二维码与倒计时，手机 PDD App 扫一扫并确认即可
- 扫码成功或超时（默认 180 秒）后，脚本会自动删除网页扫码页与 PNG，凭证不残留

> 网页扫码页说明：青龙的 nginx web root 通常是 `/ql/static/dist`，脚本会自动检测（也可用 `PDD_BYBT_STATIC_DIR` 指定）。日志里的网页地址需要设置 `PDD_BYBT_PANEL_URL=http://<面板地址>` 才会带完整域名；该页面在扫码等待期间**免登录可访问**，请勿在不可信网络使用，脚本会在结束后自动清理。

**方式 B**：本地 `--login` 扫码后，把生成的 `pdd_bybt_cookie.txt` 上传到青龙脚本同目录（`docker cp` 或脚本管理）。该文件每行一个账号 Cookie，扫码续期时会自动按账号合并更新。

**方式 C**：青龙 → 环境变量 → 新建 `PDD_BYBT_COOKIE`，值为 Cookie 字符串（多账号换行分隔或用 `@@` 分隔）。

> 三种方式可同时存在：环境变量与 `pdd_bybt_cookie.txt` 按 `pdd_user_id` 去重合并，**同一账号以文件里的新 Cookie 为准**，扫码续期后无需修改环境变量。

### 4. 创建定时打卡任务

青龙 → 定时任务 → 创建任务：

- 名称：`PDD 百亿补贴会员打卡`
- 命令：`task pdd_bybt_checkin.py`（子目录则 `task myscript/pdd_bybt_checkin.py`；若 `task` 找不到脚本，改用 `python3 /ql/scripts/pdd_bybt_checkin.py`）
- 定时规则：`10 8,20 * * *`（每天 8:10、20:10 各跑一次；第二次已打卡自动跳过）

保存后点「运行」验证，日志应类似：

```
===== PDD 百亿补贴会员 每日打卡 =====
账号池：环境变量 0 个 / Cookie 文件 1 个（/ql/data/scripts/pdd_bybt_cookie.txt），合并去重后 1 个
[账号 1234****567] 页面状态：今日=第2天 已打卡（status=1），积分 475
[账号 1234****567] 今日已打卡，跳过
===== 完成：成功 1/1 =====
```

## 多账号

- 账号池来源：环境变量 `PDD_BYBT_COOKIE`（多行或 `@@` 分隔）+ Cookie 文件 `pdd_bybt_cookie.txt`（每行一个账号），按 `pdd_user_id` 去重合并
- 日常任务逐个执行，账号间随机等待 2~5 秒；单个账号失效/失败不影响其他账号，最后汇总 `成功 x/N`
- 某个账号失效时，仅对该账号拉起扫码登录；若扫的账号和失效账号不一致，日志会提醒「新账号已入库，原失效账号仍需单独扫码」
- `--login-count N` / `PDD_BYBT_LOGIN_COUNT=N` 可连续扫码登录 N 个账号

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `PDD_BYBT_COOKIE` | 空 | 初始 Cookie（多账号换行或 `@@` 分隔）；与文件合并，同账号文件优先 |
| `PDD_BYBT_COOKIE_FILE` | `<脚本目录>/pdd_bybt_cookie.txt` | Cookie 文件路径（每行一个账号，自动读写，权限 600） |
| `PDD_BYBT_AUTO_LOGIN` | `1` | 1=Cookie 失效自动拉起扫码登录；0=只报错退出 |
| `PDD_BYBT_LOGIN_TIMEOUT` | `180` | 单个账号扫码等待秒数 |
| `PDD_BYBT_LOGIN_COUNT` | `1` | `--login` 连续扫码登录的账号个数 |
| `PDD_BYBT_QR_PNG` | `<脚本目录>/pdd_login_qr.png` | 登录二维码 PNG 输出路径 |
| `PDD_BYBT_PANEL_URL` | 空 | 青龙面板外部地址（如 `http://192.168.1.10:5700`），用于日志打印完整网页扫码地址 |
| `PDD_BYBT_STATIC_DIR` | 自动检测 `/ql/static/dist` → `/ql/static` | 青龙静态目录，存在且可写时生成网页扫码页 |
| `PDD_BYBT_DRY_RUN` | `0` | 1=只查状态，不调用打卡接口 |
| `PDD_BYBT_FORCE` | `0` | 1=已打卡也强制 POST 一次（联调排查用） |

## 命令行参数

| 参数 | 说明 |
|---|---|
| `--login` | 扫码登录并更新 Cookie，随后执行一次打卡 |
| `--login-count N` | 连续扫码登录 N 个账号（配合 `--login`） |
| `--list` | 查看账号池（UID 脱敏、Token 长度） |
| `--dry-run` | 只查状态，不调用打卡接口 |
| `--force` | 已打卡也强制调用一次打卡接口（联调） |
| `--no-auto-login` | 禁用「Cookie 失效自动拉起扫码」 |

## 目录结构

```
pdd-bybt-checkin/
├── pdd_bybt_checkin.py   # 主脚本（打卡 + 扫码登录 + 自动续登）
├── README.md
├── LICENSE
└── .gitignore
```

运行后会生成（已加入 `.gitignore`，含登录凭据，请勿提交/外传）：

- `pdd_bybt_cookie.txt`：账号池 Cookie 文件
- `pdd_login_qr.png`：扫码登录二维码图片
- 青龙静态目录下临时的 `pdd_bybt_login_qr.html` / `pdd_bybt_login_qr.png`（登录结束自动删除）

## 常见问题（FAQ）

**Q：日志里的字符二维码 PDD App 扫不出来？**
A：青龙日志页字体/行高不是终端等宽块状，字符二维码会被拉伸。请使用日志里的「网页扫码」地址（需设置 `PDD_BYBT_PANEL_URL`），或从容器里取出 `pdd_login_qr.png`（`/ql/scripts/pdd_login_qr.png`）打开扫码。

**Q：网页扫码地址打不开 / 404？**
A：该页面只在任务等待扫码的有效期（默认 180 秒）内存在，登录成功或超时会被自动清理。重新运行扫码登录任务即可。若日志没有打印网页地址，说明脚本没找到可写的静态目录，可设置 `PDD_BYBT_STATIC_DIR=/ql/static/dist`（这是青龙 nginx 的 web root）。

**Q：日志提示 Cookie 已失效（HTTP 424 / error_code=40001）？**
A：登录态过期或同一账号在别处重新登录被顶掉。默认会自动拉起扫码登录（`PDD_BYBT_AUTO_LOGIN=1`）；若关闭了自动扫码，手动运行一次 `--login` 任务即可。

**Q：接口返回「系统繁忙，请稍后再试」？**
A：可能触发了平台风控或频率限制。脚本已按失败处理并提示；不要短时间反复重试，等一段时间或次日再试。日常任务一天 1~2 次即可。

**Q：需要密码登录吗？**
A：不需要。PDD 网页登录仅支持手机验证码/扫码，没有密码登录；验证码登录需要 `screen_token`/指纹且易触发滑块，因此本项目采用官方扫码登录。

**Q：同一账号在别处登录后 Cookie 失效？**
A：正常现象。重新扫码登录即可，脚本会按 `pdd_user_id` 更新对应账号的 Cookie。

**Q：青龙里 `/ql/scripts` 和 `/ql/data/scripts` 的关系？**
A：不同版本镜像的挂载方式可能不同；脚本默认把 Cookie 文件放在脚本同目录（`<脚本目录>/pdd_bybt_cookie.txt`），无需手工指定。日志里会打印实际路径。

## 安全与隐私

- `pdd_bybt_cookie.txt`、环境变量 `PDD_BYBT_COOKIE` 中的 `PDDAccessToken` 等同于登录态，**切勿提交到 Git、发给他人或贴到公开渠道**
- 本仓库不包含任何账号、Cookie、Token 或抓包数据；`.gitignore` 已忽略相关文件
- 本脚本只调用 PDD 自身页面接口完成打卡与扫码登录，不收集、不上传任何数据

## 免责声明

本项目仅供个人学习、研究与自动化技术交流使用，与 PDD 官方无关。使用者应遵守相关平台的服务协议与法律法规，自行承担使用风险；因使用或滥用本项目造成的账号限制、损失或纠纷，作者不承担责任。接口与风控策略可能随时调整，导致脚本失效。

## License

[MIT](LICENSE)
