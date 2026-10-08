# 第二轮对抗性复查（2026-10-08）

**前提不变**：无鉴权、公网可达（免费 Cloudflare 随机域名隧道）、单进程跑在主人的 Windows 电脑上、
不租服务器、不加重依赖。本轮不改任何产品范围（v1 边界仍由用户逐条写死）。

**这一轮专门查上一轮没覆盖的东西**：`?lite=1`（df51122，上一轮之后新写、只有 10 条测试）、
长时间运行/真实使用几天后的状态、以及测试本身是不是真的能拦住回归。

**分工**：四路只读子代理（后端 HTTP 面 / 媒体代理与 lite / 两端客户端 / 测试文档运维），
主代理逐条亲自读代码或跑复现后才动手。子代理的结论里被推翻或降级的都记在下面。

---

## 已确认并已修（提交 b670558 / 6f30a55 / 2146262）

| # | 严重度 | 位置 | 问题 | 证据（不是推理的部分） |
|---|--------|------|------|------------------------|
| G1 | **P0** | `routes.py:142,167` | 客户端中途断连，下载名额永久占死；且 `acquire()` 没有死线，后来者无限转圈 | **主代理实测**：真 uvicorn + 假图床，`MEDIA_MAX_CONCURRENT=2`，两次"读到第一字节就 RST"→ 名额占用停在 2 不动（+0.5s/+3s/收尾都测过），第三次请求只能排队挂死。原因是释放挂在被挂起的异步生成器的 `finally` 上，那要等 GC。改为 Starlette 必跑的 `background` + 幂等 release + 20 秒排队上限；同样三次中断后名额归零 |
| G2 | **P0** | `media_proxy.py:308` | `?lite=1` 的解码/缩放/重编码在事件循环上跑 | 两个子代理各自测到 113/180/441 ms；主代理确认调用点没有 `run_in_threadpool`。挪进工作线程，并新增回归测试：假压缩函数里 `sleep(0.25)`，用 ticker 量循环最大间隔 < 0.1s，且**必须真的调用过**压缩函数（否则测试自欺） |
| G3 | **P0** | `main.py:102` | 请求体上限只看声明的 `Content-Length`；分块 POST 绕过，而 FastAPI 在**限流之前**就把 body 整个读进内存 | 读了 fastapi 0.141.1 `routing.py`：`:433 body_bytes = await request.body()` 早于 `:481 solve_dependencies`。本机黑盒：chunked POST → 413，resolver 一次没被打 |
| G4 | P1 | `image_lite.py:65` | 「压缩绝不报 500」是假的：`DecompressionBombError` 直接继承 `Exception`，不在捕获列表里 | 本机 Pillow 12.0.0 实测 MRO；子代理用 65 字节的 PNG 谎报 30000×30000 复现 500 |
| G5 | P1 | `image_lite.py:43` | 40MB 上限只约束**压缩后**体积；几十千克的 PNG 谎报 1 亿像素会被真的解码 | 子代理实测 308KB/100MP → 峰值 RSS 860MB、0.7 秒；×4 名额就是 3.4GB。现在先按像素数拒绝（>4000 万） |
| G6 | P1 | `image_lite.py:47` | 动图被悄悄压成静帧（画面被改，不是省流量）；EXIF 旋转既不生效也不保留 | 子代理用真图测到 GIF 3 帧 → 1 帧 JPEG；主代理发现 **Pillow 打开 GIF 时 `n_frames` 仍是 1**，所以按帧数判断没用，改成 `seek(1)` 试探（对所有格式都成立），GIF/WebP 各一条测试 |
| G7 | P1 | `parthdl.py:154` | 每次解析都新建 `InstagramDownloader`，而 parth-dl 的 30 次/分钟计数器存在于实例里 → 这个保护从来没生效过 | 读了 `.venv/.../parth_dl/core.py:102-104`（每实例新建 `RateLimiter(30/60s)`）与 `utils.py:186-198`（自带 `threading.Lock`，所以可按线程复用）。改为按线程持有实例 + 新增 30 次/分钟本机总闸 |
| G8 | P1 | `main.py:127,144` | 错误日志把整条 `/media/{token}/...` 写进 `server.log`，token 是 base64，解出来就是 Instagram 签名直链 | `grep -c "/media/eyJ" backend/server.log` = 1（上一轮 README 写的"日志里已无签名直链"并不成立）。现在只记文件名，并有 `safe_log_path` 测试 |
| G9 | P1 | 小程序 `index.js:100` | 保存进行中再点一次「开始解析」会把 `saving` 清掉 → 两轮同时写相册（顺序错、报数只算最后那批、下载互抢名额） | 读代码确认 `onParse` 无 `saving` 守卫、按钮的 `is-disabled` 只是样式；46 条测试里没有任何一条在保存中调过解析 |
| G10 | P1 | 小程序 `index.js`/`save.js` | 重试把已经存好的再存一遍 → 相册里全是重复图（而这些图是拿去喂 AI 的）；权限中途被收回时剩下几个被 `break` 掉却报成"失败" | `saveAll` 一直收到完整 `result.items`。改为回报 `savedItems`，重试只补差额；文案分成"N 个失败：原因"和"还差 N 个（相册权限没开）" |
| G11 | P1 | `wx-mock.js:81` | 模拟的 `downloadFile` 把调用方传的 `timeout` 吞了 —— **和上次 `filePath`/`tempFilePath` 是同一类坑**：删掉真实代码里的超时，38 条测试照样全绿 | `request` 那边记了 timeout 并有断言，`downloadFile` 没记。现在记录 + 真的执行（预算取微信默认 60s）；预算按隧道实测吞吐从 180s 提到 10 分钟 |
| G12 | P1 | `index.wxml:41,66` | 隧道上小程序九宫格先拉 6 张原图（≈10MB）才谈保存 | 预览改带 `?lite=1`，存进相册的路径一个字没动（新测试断言 `downloadFile` 里不含 lite） |
| G13 | P1 | 两份验收脚本 | `live_http_check.mjs` 探非法 token 漏了路由最后一段 → 先撞 404，**健康后端也永远报「1 项失败」**；两份脚本的字节嗅探漏 PNG/WEBP；`live_check.py` 把真实媒体写进没被忽略的 `backend/` | 对照路由 `/media/{token}/{name}`；改为复用后端 `_magic_ok`，输出改到已忽略的 `live-out/`，并补一项 `?lite=1` 实测 |
| G14 | P1 | 测试本身 | 三处"看着有其实拦不住"：206 分片那条断言写成 `status in (200,206)` 而 mock 永远回 200（把被保护的那行改回旧行为，238 条照样绿）；把 `slot.release()` 从 `finally` 挪到循环后 —— 238 条全绿；把 app.js 的 `?lite=1` 删掉 —— 238 条全绿 | 子代理做了变异验证，主代理复述了具体位置。三条都已补成能红的断言（mock 真的回 206、名额测试真的只读一个 chunk 后放弃、网页版三条加文本守卫） |
| G15 | P1 | 测试不 hermetic | `test_default_media_caps...` 调 `get_settings()` 读机器环境变量：`MAX_MEDIA_BYTES=629145600 pytest` → 1 failed | 主代理在本机重跑确认；改成把 `os.environ` 换成空字典后再断言默认值 |
| G16 | P2 | `api.js`/`save.js` | 隧道域名换了以后报的是"网络出了点问题"，而这恰恰是唯一需要人去改 `config.js` 的失败 | 原来只匹配 `url not in domain list`；现在解析不了/连不上分开说，带 `trycloudflare` 地址时直说"域名可能变了，去抄新地址" |
| G17 | P2 | 网页版 | 多张失败只报最后一张；`download` 属性自己编的后缀可能和 lite 真实字节不符；点「下载」把页面顶掉后粘的链接没了 | 失败合并成一条列表；文件名交给 `Content-Disposition`；链接存 `sessionStorage`（结果不存：token 半小时就过期，存下来只会是一排裂图） |
| G18 | P2 | `media_proxy.py:330` | lite 结果是另一份文件，却仍带 `Accept-Ranges` 并转发 Range：对 lite 地址发 Range 会把**原图**当成省流量档发出去 | lite + 图片时不再转发 Range（视频仍保留，iPhone 拖进度条要用） |
| G19 | P2 | `main.py:46` | `httpx.Timeout(300,...)` 把连接池等待也设成 300 秒，池子卡住看起来就像 CDN 慢 | pool 改用 connect 超时 |
| G20 | P0 | 仓库 | 上一轮验证留下的 `items.txt`/`p.json`/`uu.txt` 被提交进 git，里面是当时的隧道域名 + 带签名的媒体地址（base64 里就是 Instagram 直链） | `git log --diff-filter=A` 定位到 0b56c99/df51122 两个提交。已 `git rm --cached` 并入 `.gitignore`；磁盘文件没删；token 当时就带 30 分钟过期，实际暴露有限，但在"知道网址就能取"的模型下这类东西不该进历史 |

运维口径**没有变化**：uvicorn 仍然必须带 `--no-proxy-headers`。新增两个可调项
`MEDIA_QUEUE_WAIT`（默认 20 秒）、`RATE_LIMIT_PARSE_TOTAL_PER_MIN`（默认 30 次/分钟）。

---

## 看过但判定不改（写清楚，免得下一轮又有人来"修"）

| 来源 | 结论 |
|------|------|
| 两个子代理：`base_url()` 在没有 `PUBLIC_BASE_URL` 时用请求 `Host` 拼媒体地址 | **不动代码**。两个客户端都把媒体地址钉回自己连的那个 origin（`toApiUrl`/`toSameOriginUrl`，上一轮的 C2），被污染的 Host 只会回给发起者自己；而免费隧道域名每次变，写死 `PUBLIC_BASE_URL` 反而是让人每次重启多改一处。仍属已知限制 |
| 子代理：给 lite 结果加进程内缓存 + single-flight | **不做**。能省掉"看预览 + 点下载"各压一次，但代价是媒体字节在进程里驻留更久，且要新增淘汰逻辑；已在 README 已知限制第 11 条如实写明当前每次现压。G1 修好后这件事只剩 CPU 账，不再威胁可用性 |
| 子代理：网页版给每张图单独设超时/进度 | **不做**。最坏情况已被后端 300 秒死线兜住（超时后 `onerror` 会说清第几张），加一套 per-image 计时器换来的只是提前几分钟知道失败。记在已知限制第 12 条 |
| 子代理：`--no-proxy-headers` 要靠"启动时自检"保证 | **不做自检**（应用内拿不到 uvicorn 的 config），改为：README 把这条提到"才是必须带的启动参数"的位置 + 写清少了它的后果。做成一键启动脚本是运维改动，等用户点头 |
| 上一轮就定下的：无口令、token 不加密、限流额度、部分 CDN 节点本机不通、不做鉴权/付费托管 | 全部维持原结论，理由见 `2026-09-29-adversarial-hardening.md` |

---

## 验收结果

- 后端 `pytest`：**252 passed**（238 → 252，新增 14 条全是对抗性回归），`pyflakes app tests scripts` 干净
- 小程序页面逻辑：**46 pass / 0 fail**（38 → 46）
- 名额泄漏复现脚本重跑：同样三次"读到第一字节就 RST"，占用从 `2/2 永久` 变成 `0`
- 本机黑盒（真 uvicorn，只绑 127.0.0.1，未打 Instagram）：`/healthz` 正常、`/app/` 与 `/app/app.js` 都是
  `cache-control: no-cache`、乱造 token → `invalid_media`、chunked POST → 413 且 resolver 一次没被调用、
  20KB 声明体 → 413、`server.log` 里 `grep -c "/media/eyJ"` = 0
- **没做**：真机（iPhone + 微信）验证。G9/G10/G12 三条改的是手机上的保存与预览行为，按上一轮的教训
  （"Chrome 里 4/4 正常、微信里 0/4 正常"），必须真机点一遍才算数
