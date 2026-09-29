# 对抗性审查与加固 实施计划（2026-09-29）

> **给执行方：** 本文件是唯一的进度与结论台账，边做边改。每个 Task 的步骤用 `- [ ]` 勾选，
> 完成后立刻勾掉并把结果写进「发现台账」。修复一律走 TDD：先写会红的测试，再改代码。

**Goal:** 在**不新增任何产品功能**的前提下，把已上线公网的 Instagram 下载服务里所有能被外部触发的缺陷找出来并修掉。

**Architecture:** 后端 FastAPI（`backend/app`）+ 微信小程序（`miniprogram`）+ 手机网页版（`backend/app/web`）。
安全边界只有两条：HMAC 媒体 token、以及"只允许 Meta CDN 主机"的 SSRF 白名单。审查以这两条为中心展开。

**Tech Stack:** Python 3.12 / FastAPI / httpx / parth-dl(第三方，只读不改) / pytest；小程序原生 JS + Node 自测脚本。

**Spec:** 项目范围见 `README.md` 与记忆库 `project-ins-download-mvp.md`（v1 边界写死，第二阶段未点头）。

## Global Constraints

- **不加功能**：不做登录、鉴权、历史、收藏、统计、Story、私密内容、云端部署、买域名。用户明确拒绝。
- **无鉴权是既定事实**：公网可达 + 只靠链接不传播，是用户选定的方案。审查目标是"在无鉴权下尽量不作恶"，不是补鉴权。
- 不修改 `backend/.venv` 里任何第三方代码；parth-dl 只能通过公开 API 调用。
- 不把 `backend/.env` 内容（含真实 SECRET_KEY）打印到任何输出、日志或提交里。
- 测试基线：后端 **170 passed**、小程序 **23 passed**、`pyflakes app tests scripts` 干净。任何 Task 收尾都必须≥基线且全绿。
- 每个 Task 结束提交一次 git commit（仓库已于本次审查初始化为 `97ae95f` 基线）。

---

## Phase A：基线（已完成）

- [x] `git init` + 基线提交 `97ae95f`，`.gitignore` 补 `backend/server.log`、`*.bin`、`.playwright-mcp/`
- [x] 确认 `.env` 未被纳入版本控制（staged 49 个文件，无密钥）
- [x] 记录基线测试数：后端 170 / 小程序 23

## Phase B：对抗性审查（四路并行）

- [x] **B1 后端 HTTP 面**（子代理，只读）：token 伪造/篡改、SSRF、输入校验、限流可信度、内存与连接占用、信息泄漏、响应头注入
- [x] **B2 媒体代理与解析层**（子代理，只读）：主机白名单与重定向、字节嗅探、大小上限、重试、parth-dl 异常翻译、文件名生成
- [x] **B3 客户端两侧**（子代理，只读）：网页 XSS/DOM 注入、token/referrer 卫生、剪贴板、iPhone 保存与下载、小程序与后端校验是否互相打架、Node mock 与真实微信 API 的偏差
- [x] **B4 黑盒实弹探测**（主代理，打本机 127.0.0.1:8000，不打公网隧道以免骚扰 Instagram/同事）：见下方清单
- [x] **B5 交叉复核**：对 B1–B4 每条结论亲自读代码或复现，标 CONFIRMED / REJECTED / UNVERIFIED

### B4 黑盒探测清单（每条都要记录实际返回码/耗时）

1. `/api/instagram/parse`：非 JSON、超大 body(10MB)、缺字段、字段类型错、url 是数组、超长串、含控制字符、`file:///`、`javascript:`、`http://169.254.169.254/`、内网 `127.0.0.1:8000`、`198.18.0.1`
2. `/media/{token}/{name}`：空 token、乱码 token、签名末位翻转、payload 改 host 但签名不变、超长 token、token 里带 `../`、`name` 带 CRLF/引号/`..%2f`
3. `Range`：`bytes=0-999999999999`、`bytes=-1`、`bytes=abc`、多区间 `bytes=0-1,3-4`
4. 限流：同一 IP 换 `X-Forwarded-For` 能否绕过；`X-Forwarded-For` 伪造是否污染日志与限流键
5. 静态挂载目录穿越：`/app/../.env`、`/app/%2e%2e/.env`
6. 公开面：`/docs`、`/openapi.json`、`/redoc`、`/healthz` 是否在公网可读，泄漏了什么
7. 并发占用：并行拉多个大文件，看信号量与内存是否兜住
8. CORS：预检与带 Origin 的请求，看是否反射任意来源

---

## Phase C：发现台账

> 严重度：P0 可被外部直接利用造成实际损失；P1 边界缺陷但需前提；P2 健壮性/体验；P3 观察项。
> 状态：OPEN（待修）/ FIXED（已修+测试）/ REJECTED（复核后判定非缺陷，写清理由）。
> 来源：B1=后端HTTP面、B2=媒体代理与解析层、B3=客户端两侧、B4=本机黑盒探测、M=主代理亲自复核。

### 已确认待修（B5 复核结论：以下每条主代理都亲自读过代码或跑过复现）

| # | 严重度 | 位置 | 问题 | 攻击/复现 | 状态 |
|---|--------|------|------|-----------|------|
| F1 | **P0** | `config.py:12` | `load_dotenv` 找的是仓库根的 `.env`，真实文件在 `backend/.env`，**从来没被读过**；公网服务一直用源码里写死的 `dev-only-insecure-secret` 签 token，且 `TRUST_PROXY_HEADERS` 静默失效 | 主代理实测：`parents[2]/.env exists=False`、`secret_is_dev_default=True`、`trust_proxy_headers=False`。任何人照源码离线伪造 token，可让服务器以主人 IP 去抓任意 Meta CDN 路径，且伪造 token 永不过期 | FIXED |
| F2 | **P0** | `rate_limit.py:65,37,40` | 取 XFF **最左**跳（攻击者可控）→ 限流可绕过；`limit<=0` 直接放行；`max_keys` 不是硬上限，攻击者可无限堆 key | 子代理实测 `parse_limit_per_min=1` 时换 XFF 连打 5 次全 200；`max_keys=100` 灌 5000 个新 key 后 `len(_hits)==5000`。另：uvicorn 默认 `proxy_headers=True` 也会用 XFF 最左跳改写 `request.client`，所以这条不受 F1 影响、一直成立 | FIXED |
| F3 | **P0** | `routes.py:129-135` + `media_proxy.py:157-169` | 信号量只圈住"取"，`Response(content=body)` 在**槽已释放后**才发；整文件进内存且 `b"".join` 翻倍 | 8 并发 ×(120MB 分块+120MB 合并)≈**1.9GB** 峰值；慢客户端把已缓冲的 body 拖住，上限只受 300 次/分钟约束 → 无界内存 | FIXED |
| F4 | **P0** | `routes.py:44-50` | `wait_for` 杀不掉已经钻进 parth-dl 阻塞 urllib 的线程，且解析**没有并发上限** | 打 ~40 个有效链接即可占满 AnyIO 默认工作线程，连带把 `/app/` 的静态文件读取一起卡死（网页打不开） | FIXED |
| F5 | P1 | `main.py:43-47` + `media_proxy.py:181-186` | `media_total_timeout=300` 实际只落到 httpx 的 write/pool，**没有整请求墙钟死线**；重试还会把槽再占一轮 | 子代理实测 `httpx.Timeout(300,connect=10,read=30).as_dict()` → read=30/write=300/pool=300。CDN 每 29 秒挤 1 字节即可永久钉死一个槽 | FIXED |
| F6 | P1 | `dto.py:14` `routes.py:63` | 请求体没有大小上限，20MB 的 JSON 会先整个读进内存再判 | 子代理实测 20MB 请求体仍被完整读取解析 | FIXED |
| F7 | P1 | `main.py:31-36` | httpx 记 INFO，把带签名的 CDN 整条 URL 写进 `server.log` | 日志里已有多条 `HTTP Request: GET https://…cdninstagram…` | FIXED |
| F8 | P1 | `parthdl.py:142` `:82` | `normalize_info` 在 `try` 外面；`width/height/duration` 不校验类型 | 子代理喂字符串尺寸 → 漏出 `TypeError` 变 500；`width=[1,2]` 能一路走到 DTO 触发 `ResponseValidationError` | FIXED |
| F9 | P1 | `media_proxy.py:101,111` | `[:80]` 截断发生在拼后缀**之后**，长 id 会得到没有后缀的文件名 → 又踩回昨天那个坑 | 实测 `media_filename("A"*300,1,cdn,"image")` → 80 个 A、**无扩展名** | FIXED |
| F10 | P1 | `media_proxy.py:151-154` `routes.py:28` | 嗅探用 `magic in head[:12]`（子串，不是前缀）；206 分片也走全量嗅探；`RANGE_RE` 放行无意义的 `bytes=-` | 实测 `_sniff_ok(b'{"BM":true}xxxx',"image","image/png") is True`；`b"<html ftypzzzz"` 冒充 mp4；`RIFF....AVI ` 冒充 webp；`Range: bytes=0-1` 打 JPEG → 415（**iPhone 拖动视频进度条正是这么干**，很可能是之前 Reels 偶发失败的真相） | FIXED |
| F11 | P2 | `media_proxy.py:84-95` | 上游给个坏端口（`Location: https://cdninstagram.com:abc/x`）时 `parsed.port` 抛 `ValueError` 冒成 500；`evil.test\.cdninstagram.com`、`cdninstagram.com..` 能过主机检查（不可利用，纵深不足） | 子代理实测抛 `ValueError: Port could not be cast to integer value as 'abc'` | FIXED |
| F12 | P2 | `media_proxy.py:126-139,164` | 没带 `Accept-Encoding: identity`，而 `aiter_raw()` 拿的是**未解码**字节 → 上游若回 gzip，必被嗅探拒成 415 | 代码路径推理，待实测 | FIXED |

### 复核后判定"不修"（写清理由，避免下次又有人来"修"）

| # | 建议来源 | 结论 |
|---|----------|------|
| R1 | B1#10/B2#10：`httpx(trust_env=False)` | **拒绝**。这台电脑是靠本机代理出口才连上 Instagram 的，`trust_env=False` 会直接砍掉媒体抓取。记忆库 `project-ins-download-mvp` 已记：parth-dl 与 httpx 都依赖 `HTTPS_PROXY` |
| R2 | B1#10：uvicorn 改 `--host 127.0.0.1` | **拒绝**。局域网直连是日常主路径（小程序填 `192.168.0.96:8000`），关到回环等于废掉最快的一条路 |
| R3 | B1#7：token 正文只是 base64，持有者可解出 CDN URL，建议 Fernet 加密 | **不做加密**。实测 `cryptography` 未安装，为一句话的纵深引入新依赖不值；能拿到 token 的人本来就是刚解析过这条帖子的人。改为在 README 已知限制里如实写清 |
| R4 | 通用建议：加鉴权/口令 | **不做**。用户明确拒绝，公网可达是知情选择 |
| R5 | B2#6：给 `CONTENT_TYPES` 补 `image/heic`/`image/avif` | **不补**。补了也过不了字节嗅探，等于把 415 变成 500；实测上游带 `stp=dst_jpg` 时回的是 `image/jpeg` |

## Phase D：修复任务

### 批次 1（P0 安全）：F1+F2+F4+F6 → 一次提交
### 批次 2（P0/P1 资源与内存）：F3+F5 → 一次提交
### 批次 3（P1 健壮性）：F7+F8+F9+F10+F11+F12 → 一次提交
### 批次 4（客户端）：C1 正则边界与免协议前缀兼容、C2 媒体地址钉本域、C3 网页 fetch 超时、C4 去掉加载即读剪贴板、C5 CSP+referrer、C6 域名被拦专属提示、C7 剪贴板"无权限"与"空"分开、C8 下载阶段进度、C9 中途掉权限保留已存数、C10 删死代码 `|| res.filePath` 并补 mock 失败态、C11 长文案 toast 用 none、C12 过期链接页内提示

## Phase E：验收门（全部通过才算完成）

- [x] 后端 pytest 全绿，且新增测试数 ≥ 确认缺陷数
- [x] `pyflakes app tests scripts` 无输出
- [x] 小程序 Node 测试全绿
- [x] 本机真实链接复测：单图 / 图集 / 混排 / Reels 视频各一条，解析+媒体字节校验通过
- [x] 公网隧道端到端复测：`/healthz`、`/app/`、解析、真实下载
- [x] B4 清单里每一条攻击请求重放一次，全部得到安全响应
- [x] README 与发现台账同步（已知限制如实写，不粉饰）

---

## 完成记录（2026-09-29）

**提交**：`97ae95f` 基线 → `afcb2a4` P0 安全 → `d51c299` 内存/超时 → `e66f5aa` 嗅探/解析健壮性
→ `4f3399e` 限流身份识别 → `5184fab` 两端客户端 + README。

**测试基线变化**：后端 170 → **225 passed**（新增 55 条对抗性回归），`pyflakes` 干净；
小程序 Node 23 → **38 pass / 0 fail**。

**B4 黑盒复测（打本机，公网隧道另测）**：伪造 dev 密钥的 token 已被拒；26 次换假 IP 的解析
在前 20 次后全部 429；200KB 请求体 413；6 路并发解析出现 503 且被拒的请求没打到 Instagram；
`bytes=0-1` 返回 206 不再是 415；`server.log` 里已无签名直链；真实图集 4 张全部 `.jpg` 且字节为 JPEG。

**公网隧道复测**：`/healthz`、`/app/`、真实解析 4 图全部加载、图片与下载链接都钉在本域、
CSP 与 no-referrer 生效、视频在 `media-src 'self'` 下仍可播放。

**查过但判定不是缺陷的一条**：同一图集里指向 `scontent-tpe5-1.cdninstagram.com` 的两张图稳定 502。
绕过后端直接请求同一个 Instagram 直链得到同样的 ConnectError，说明是这台机器到那个边缘节点不通；
且 parth-dl 每条只给一条直链，没有可退的备选地址。因此不加"失败后重新解析"这种会增加上游请求的补丁，
只在 README 已知限制第 3 条写清证据。

**运维口径变化（必须告诉用户）**：uvicorn 启动命令新增 `--no-proxy-headers`。
不加它，uvicorn 会用攻击者可任意伪造的 `X-Forwarded-For` 最左一跳改写客户端地址，限流形同虚设。

---

## 事后回滚：C5 的 CSP 在微信内置浏览器里把图片打挂了（2026-09-29 16:31 用户实测）

现象：手机上解析成功（日志 16:30:17 `Ddr6MaMGJSR` 图集 4 项），但图片是裂开的灰块，点「下载」得到 0 B。
排查：同一时刻从本机走同一条隧道请求同一条链接的 4 个媒体地址，全部 200、字节确认是 JPEG、
响应头只有 `Content-Length` 没有 `Transfer-Encoding` —— **服务端没问题，问题在页面这一侧**。

处理：
1. **撤掉 `<meta http-equiv="Content-Security-Policy">`**。微信会在页面里注入自己的脚本，`script-src 'self'`
   连它一起拦，iOS 微信里就表现为图片渲染不出来。这层 CSP 本来就是"纵深防御"，审查当时也确认
   页面没有任何 `innerHTML`、图片地址已钉本域，删掉不减少实际防护。`no-referrer` 保留。
2. **去掉图片的 `loading="lazy"`**。微信 webview 对懒加载不可靠，一条链接最多六张，省流量没有意义。
3. **`/app/` 整站改发 `Cache-Control: no-cache`**。手机会缓存页面文件，不改的话修好了用户看到的还是旧页面；
   只给 HTML 加不够，HTML 新了 JS 还是旧的。没变时浏览器只会拿 304。
4. **加了两处可观测性**：图片 `onerror` 时在页面上说清第几张失败（不再只留一个裂开图标）；
   后端为每次成功取媒体补一条不含 token 的紧凑日志，用来区分"请求根本没到服务器"和"服务器返回正常"。

教训：**手机网页版的改动必须用微信内置浏览器实测**，Playwright/Chrome 通过不代表微信通过——
这次就是 Chrome 里 4/4 正常、微信里 0/4 正常。

---

## 追加：图片省流量档 `?lite=1`（用户实测"还是很慢"之后）

实测隧道吞吐 **~20 KB/s**，而 Instagram 原图常见 3072×4096 / 1.8MB —— 一张图 90 秒、
一个 12.6MB 视频 10 分钟。日志显示 17:00 之后 19 次取媒体 **0 次失败**，说明 CSP 那次修复生效了，
剩下的纯粹是带宽。

做法：新增 `app/services/image_lite.py`，网页版图片默认带 `?lite=1`，长边压到 1080、JPEG 质量 82；
带透明通道的图保持 PNG（压成 JPEG 会把透明底变黑）；**压不动就原样返回**，任何异常都退回原字节，
绝不因为压缩把能看的图变成 500。视频一律不压。小程序不压（局域网拿原图）。
压缩后真实格式变了会同步改 `Content-Type` 和文件名下后缀，避免"写着 .png 实际是 JPEG"。

同一图集实测：187KB→66KB、174KB→61KB、**1822KB→85KB（省 95%，90 秒→约 4 秒）**、
本来就 810×1080 的 157KB 原样返回。整册 2340KB→369KB。

新增依赖 Pillow==12.0.0（用户选定该方案时已确认代价）。测试 228 → **238 passed**。
