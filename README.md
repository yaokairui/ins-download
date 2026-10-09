# INS 下载 · 微信小程序 MVP

一句话流程：**复制 Instagram 链接 → 打开小程序 → 点「开始解析」→ 点「保存全部」→ 相册里就有了。**

只做公开内容：Reels、单图帖子、视频帖子、多图图集、图片+视频混合图集。
没有登录、没有会员、没有广告、没有云端历史。

```
微信小程序  ──POST /api/instagram/parse──▶  Python 后端（FastAPI + parth-dl）
    ▲                                            │
    └──────GET /media/{token}────────────────────┘
              自己域名代理，小程序永远看不到 Instagram 直链
```

---

## 目录结构

```
ins/
├── miniprogram/                 微信小程序（只有一个页面）
│   ├── config.js                ← 唯一要改的：后端地址
│   ├── app.js / app.json / app.wxss
│   ├── pages/index/             首页 = 工具本身
│   └── utils/
│       ├── api.js               请求封装 + 错误文案
│       ├── ins-url.js           剪贴板链接识别
│       └── save.js              下载 → 存相册 → 授权处理
├── backend/                     Python 后端
│   ├── 启动后端.bat             日常启动就双击它（参数写死，含 --no-proxy-headers；文件必须存 GBK）
│   ├── app/
│   │   ├── main.py              FastAPI 应用工厂、异常兜底
│   │   ├── api/routes.py        /api/instagram/parse、/media/{token}、/healthz
│   │   ├── services/
│   │   │   ├── resolvers/       解析层（可替换）
│   │   │   │   ├── base.py      InstagramResolver 抽象
│   │   │   │   ├── parthdl.py   ParthDlResolver（唯一实现）
│   │   │   │   └── factory.py   选哪个解析器
│   │   │   ├── media_proxy.py   安全媒体代理（SSRF 白名单 / 体积 / 类型 / Range）
│   │   │   └── rate_limit.py    限流（内存实现，留了替换接口）
│   │   ├── web/                 手机网页版（index.html/app.js/style.css）
│   │   ├── models/dto.py        出入参模型
│   │   ├── utils/urls.py        Instagram 链接识别与分类
│   │   ├── utils/tokens.py      HMAC 签名的媒体 token
│   │   ├── errors.py            错误码 + 给用户看的那句人话
│   │   └── config.py            环境变量
│   ├── tests/                   252 个 pytest 用例
│   ├── scripts/live_check.py    真实 Instagram 链接验收（进程内）
│   ├── scripts/live_http_check.mjs  真实 HTTP + 真实下载验收（模拟小程序）
│   ├── requirements.txt
│   └── .env.example
├── tests/miniprogram/           46 个页面逻辑用例（Node + wx 模拟，不需要开发者工具）
├── THIRD_PARTY_NOTICES.md       parth-dl 的 MIT 声明
└── README.md
```

---

## 1. 跑后端

需要 Python 3.11+（本机 3.12 已验证）。

```bash
cd backend
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
# source .venv/bin/activate

pip install -r requirements.txt
```

上面这四步**只在第一次装环境时做**。装好之后日常启动不用敲命令——直接双击
`backend\启动后端.bat`（要绑 127.0.0.1 只给自己调试用，才手动跑下面这条）：

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

看到 `{"ok":true,"resolver":"parth-dl"}` 就说明好了：

```bash
curl http://127.0.0.1:8000/healthz
```

本地调试想省事，可以复制 `backend/.env.example` 为 `backend/.env`，把 `RATE_LIMIT_ENABLED` 设成 `false`。
注意文件名和位置：**只有 `backend/.env` 会被读取**，放在仓库根目录是无效的。

`SECRET_KEY` 上线前**必须**换成长随机串（它决定媒体 token 能不能被伪造）。现在后端会自己把关：
不开 `DEBUG` 时，如果密钥还是源码里的默认值或短于 32 字符，启动会直接报错退出，而不是悄悄用弱密钥跑起来。

只要可能开隧道，启动命令就固定带 `--no-proxy-headers`：

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers
```

因为 uvicorn 默认会拿 `X-Forwarded-For` **最左边**那一跳改写"客户端 IP"，而那个值是访问者随便填的——
限流就会被人用假 IP 绕过去。关掉它之后，直连时看到的才是真地址；走隧道的请求由代码认
Cloudflare 自己写的 `cf-connecting-ip`，客户端改不了。

## 2. 微信开发者工具里跑

1. 打开微信开发者工具 → 导入项目 → 目录选 `miniprogram/`
2. AppID：`project.config.json` 里现在填的是 `wxc2fd00ee8855c607`，那是**帮老板做的那个号**。这是私人工具，不要挂在公司资产下——换成你自己的测试号（开发者工具里选「测试号」），以后上传、体验版、域名配置也都走自己的号
3. 后端保持运行，`miniprogram/config.js` 里的 `API_BASE_URL` 默认是局域网地址 `http://192.168.0.96:8000`（不能写 `127.0.0.1`：那是手机自己，连不到这台电脑）
4. **关键一步**：右上角「详情」→「本地设置」→ 勾选 **不校验合法域名、web-view（业务域名）、TLS 版本以及 HTTPS 证书**
   （`project.config.json` 里已经写了 `urlCheck: false`，正常会自动带上）
5. 编译。在模拟器里：把一条公开的 Instagram 链接放进剪贴板 → 重新编译，输入框会自动填上 → 点「开始解析」

模拟器里点「保存全部」只会走通流程，**相册保存必须真机验证**。

## 3. 在家用：局域网直连（推荐，配一次以后重启不用再动）

前提：电脑能直连 Instagram（这台机器已验证可以），所以电脑本身就是服务器，不用买任何东西。

**先做一次性动作：把电脑的局域网 IP 固定下来。** 这是"以后重启不用重配"的关键。
登录路由器后台 → DHCP 静态绑定 → 把电脑 MAC 绑到一个固定地址（例如 `192.168.1.230`）。
不建议在 Windows 网卡设置里手填静态 IP，容易和路由器冲突。

然后：

1. 后端绑到局域网。**下面这条是绝对路径，在任何文件夹里粘贴都能跑**（不用先 cd）：
   ```
   E:\project\ins\backend\.venv\Scripts\uvicorn.exe --app-dir E:\project\ins\backend app.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers
   ```
   看到 `INFO ins resolver=parth-dl ready` 就是起来了，这个窗口别关。
   Windows 弹防火墙询问时，勾选两个网络再点「允许访问」，否则手机连不上。
   Windows 第一次跑会弹防火墙授权，点「允许」。
2. 改 `miniprogram/config.js`：`API_BASE_URL: 'http://192.168.1.230:8000'`
3. 开发者工具点 **「预览」** → 手机扫码 → 手机上点小程序右上角「···」→ **「开发调试」→ 打开** → 重新进入小程序
   - 开了「开发调试」就等于电脑上的「不校验合法域名」，所以 **http + 局域网 IP 直接可用**（已真机验证：图片、图集、Reels 视频全部能存进相册）
   - 「真机调试」能看日志，但它会在本机启动 iOS 调试代理并监听本地端口；**如果电脑挂着 TUN 全局模式的代理，这条通道容易被劫持，表现为开发者工具直接闪退**。所以：日常用「预览」，要看日志再开「真机调试」，并且先把代理切到规则模式
4. 逐条验收：
   - [ ] 单图帖子 → 预览大图 → 「保存图片」→ 相册有图、画质正常
   - [ ] 公开 Reel → 「保存视频」→ 相册能播放、时长正确
   - [ ] 3 张以上图集 → 九宫格顺序和 Instagram 一致 → 「保存全部」→ 进度「正在保存 n / N」→ 相册里数量和顺序都对
   - [ ] 图片+视频混合图集 → 视频那格带「视频」角标，存进相册的是能播的 mp4
   - [ ] 点格子能全屏滑动预览（`wx.previewMedia`）
   - [ ] 第一次进小程序弹相册授权；**故意拒绝**后再点保存 → 应弹「需要相册权限 → 去设置」，打开后能正常保存
   - [ ] 从 Instagram App「复制链接」→ 打开小程序，链接自动填进输入框，且**不会**自己开始解析

> 保存失败时，按钮上方那行会直接写出原因（例如「下载未完成：timeout」），不用连调试器也能定位。

## 4. 出门也要用：Cloudflare 免费隧道

手机不在家里 Wi-Fi 上就连不到你的电脑了。一条命令可以给家电脑发一个公网 HTTPS 地址：

```bash
cloudflared tunnel --url http://127.0.0.1:8000
# 打印出 https://随机三个词.trycloudflare.com
```

- 把 `miniprogram/config.js` 的 `API_BASE_URL` 换成这个 https 地址，重新编译、手机重新进一次
- 限流**不需要**任何开关就按访客真实 IP 算：`rate_limit.py` 认的是 Cloudflare 自己写上的 `cf-connecting-ip`，
  访客伪造不了。`TRUST_PROXY_HEADERS=true` 只管一件事——让返回的下载地址带正确的 `https` 前缀
  （Cloudflare 到本机这一跳是 http）。两个客户端都会把媒体地址钉回自己连的那个域，所以开不开都影响不到功能，
  别把它当成安全开关去找（2026-09-29 这行写反过，排查时会找错门）
- **`--no-proxy-headers` 才是那个必须带的启动参数**（见下面重启清单）：少了它，uvicorn 会拿访客随便写的
  `X-Forwarded-For` 最左一跳冒充客户端地址，限流等于没有
- 电脑不用改任何网络设置，路由器也不用配（隧道是电脑主动连出去的）

### 放假回来重启清单（就这 3 步）

1. 起后端：**在文件管理器里双击 `E:\project\ins\backend\启动后端.bat`**。窗口里会写明手机该填哪个地址，
   窗口本身就是日志，别关。
   需要把日志留到文件里时（出问题时靠它判断"请求根本没到"还是"到了但报错"），改用这条：
   `E:\project\ins\backend\.venv\Scripts\uvicorn.exe --app-dir E:\project\ins\backend app.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers 1>> E:\project\ins\backend\server.log 2>>&1`
   成功的样子：另开一个浏览器标签打开 `http://127.0.0.1:8000/healthz`，看到 `{"ok":true,"resolver":"parth-dl"}`
2. 起隧道：`"C:\Program Files (x86)\cloudflared\cloudflared.exe" tunnel --url http://127.0.0.1:8000`（这台机器已经装过 cloudflared，不需要重装、也不用注册账号），抄下打印出来的那行新的 https 地址
   成功的样子：隧道窗口里出现一行 `https://三个英文词.trycloudflare.com`，用手机浏览器打开它能看到页面
   这两个窗口**都不能关**，关了电脑就访问不了；日志只追加不清理，变大就直接删掉 `backend\server.log` 再起后端
3. 改 `config.js` 那一行 → 开发者工具重新编译 → 手机重新进一次

**免费隧道的随机域名每次重启都会变**，所以每次重启都要走这 3 步。嫌烦的话两条出路：
买个自己的域名（约 ¥60/年，**不需要备案**）做 Cloudflare 命名隧道 → 地址永久固定，再把后端和隧道设成开机自启，就变成"打开电脑直接能用"；或者直接把后端放到境外 PaaS 上，电脑关不关都无所谓。

> 一个要现场观察的风险：`trycloudflare.com` 在国内移动网络上的可达性时好时坏。如果出现"家里 Wi-Fi 正常、手机 4G/5G 连不上"，基本就是它，不是代码问题。

## 5. 网页版：发给别人用（不用小程序）

后端自带一个手机网页版，和小程序**共用同一套解析与代理接口**，不用另外部署任何东西：

- 地址：`http://<后端地址>/app/`（访问根路径 `/` 会自动跳过去）
- 本机调试：`http://127.0.0.1:8000/app/`
- 给别人用：开隧道后把 `https://<隧道域名>/` 发出去即可

**网页版的图片默认走「省流量档」**（`?lite=1`，长边压到 1080）。原因是免费隧道实测只有 ~20 KB/s，
而 Instagram 原图经常是 3072×4096 / 1.8MB 这种量级。2026-09-29 同一图集实测：

| | 原图 | 省流量档 | 省下 |
|---|---|---|---|
| 1080×1440 | 187 KB | 66 KB | 64% |
| 1080×1440 | 174 KB | 61 KB | 65% |
| 3072×4096 | **1822 KB** | **85 KB** | **95%**（90 秒 → 约 4 秒） |
| 810×1080 | 157 KB | 157 KB | 0%（本来就在阈值内，原样返回） |

只有图片走这一档，视频不压——实时转码比省下的流量更贵，所以大视频走隧道仍然很慢，这是带宽物理限制。
**网页版看到和存下的都是这一档**（长按存相册、「下载」进「文件」App，两条路都是省流量档，不是原图）；
要原图就用小程序。2026-10-08 起**小程序的九宫格预览**也带 `?lite=1`：出门走隧道时六张原图要先等十来分钟，
而点「保存全部」下载进相册的仍然是原图，预览压小不影响存下来的东西。开关和阈值在 `.env`：
`IMAGE_LITE_ENABLED` / `IMAGE_LITE_MAX_EDGE` / `IMAGE_LITE_QUALITY`。

用法和小程序一样：粘贴链接 → 开始解析 → 逐个看预览。区别只在保存方式：

| | 小程序 | 网页版 |
|---|---|---|
| 存相册 | 点一下「保存全部」批量存 | iPhone 长按图片/视频选「存储到相册」，一张一张来 |
| 另一种存法 | — | 点「下载」，文件进 iPhone 的「文件」App（喂 AI 更方便）——拿到的是省流量档，文件名由后端定的 `Content-Disposition` 决定，后缀和真实字节一致 |
| 别人要用 | 要加体验成员、要备案域名、要过审核 | 有链接就能打开 |

**给别人用的三个硬前提**（不租服务器就绕不开）：

1. **你的电脑必须开着**，关机/休眠对方就用不了
2. **隧道域名每次重启都会变**，变了要重新发一次链接
3. 国内手机网络能否稳定访问 `trycloudflare.com` **要先实测**：先让对方在**自己的 4G/5G**（不要连你家 Wi-Fi）下打开一次，能打开再往下投入

## 6. 正式发布（要给别人用才需要）

小程序正式版只能请求 **HTTPS + 已备案 + 在小程序后台白名单里**的域名：

1. 一台能直连 Instagram 的服务器（境内服务器挂上代理也能解析 Instagram——后端和 parth-dl 都会自动读 `HTTPS_PROXY` 环境变量）
2. 一个已完成 ICP 备案的域名，解析到该服务器，配好 HTTPS
3. 小程序后台 → 开发管理 → 服务器域名 → `request` 合法域名 和 `downloadFile` 合法域名 都填上
4. 后端 `.env`：`PUBLIC_BASE_URL=https://你的域名`、`SECRET_KEY=<长随机串>`、`TRUST_PROXY_HEADERS=true`（走 Nginx 时）
5. 用 `gunicorn -k uvicorn.workers.UvicornWorker app.main:app` 或直接 `uvicorn --host 0.0.0.0` + Nginx 反代

> 注意：媒体 token 是**无状态自签名**的，多 worker / 多实例部署不需要共享存储，但所有实例的 `SECRET_KEY` 必须一致。

---

## 测试与验收

```bash
# 后端单元测试（全部离线，不碰 Instagram）
cd backend && python -m pytest

# 小程序页面逻辑测试（Node 模拟 wx API，不需要开发者工具）
node --test tests/miniprogram/index-page.test.js

# 真实 Instagram 链接验收：进程内跑完整链路 + 真下载
cd backend && python scripts/live_check.py

# 真实 HTTP 验收：先启动 uvicorn，再用 Node 模拟小程序发请求
cd backend && node scripts/live_http_check.mjs
```

`live_check.py` / `live_http_check.mjs` 都支持传自己的链接：

```bash
python scripts/live_check.py "https://www.instagram.com/reel/xxxx/"
INS_PRIVATE_TEST_URL="https://www.instagram.com/p/私密帖子/" python scripts/live_check.py
```

`live_http_check.mjs` 会把下载到的真实文件放在 `backend/live-out/`，可以直接打开确认画质和内容。

---

## 已经实现

**后端**
- `POST /api/instagram/parse`：统一返回 `{type, shortcode, uploader, title, duration, items:[{type,url,index,width,height,duration}]}`
- 图集严格按 Instagram 原始顺序，图片/视频混排不重排
- `GET /media/{token}`：自有域名代理，HMAC 签名 token 携带直链，默认 30 分钟过期
- 解析逻辑全部收在 `InstagramResolver` 后面，`ParthDlResolver` 是唯一实现；只用 parth-dl 的公开包 API，没改它的源码
- SSRF 防护：只允许 `cdninstagram.com / fbcdn.net / instagram.com` 及其真实子域，强制 HTTPS，拒绝 IP、端口、userinfo、控制字符；**签发时校验一次，每次抓取和每一跳重定向再各校验一次**
- 超时（连接/读取/总时长）、体积上限、Content-Type + 文件头双重类型校验、上游 401/403/404/410/429 分类处理
- 连接层抖动自动重试一次
- Range 分段支持（视频拖动进度条要用）
- 错误码 → 中文文案统一在 `app/errors.py`，任何情况下都不把 traceback 或库报错原文吐给客户端
- 限流：按 IP 的滑动窗口，解析和下载分桶，接口预留（换成 Redis 只需替换 `app.state.limiter`）
- `/healthz`；生产模式下 `/docs` 与 `/openapi.json` 不对外

**小程序**
- 单页面，无 TabBar、无导航栈、无宫格
- 进入自动读剪贴板，只在识别到合法 Instagram 链接时填入，**绝不自动解析**
- 「粘贴链接」「清空」「开始解析」；输入框回车直接解析
- 单个内容 → 大图/视频播放器 + 「保存图片」/「保存视频」
- 多个内容 → 三列九宫格（带序号和视频角标）+ 「保存全部 N 个」，点格子用原生全屏滑动预览
- 逐个下载逐个存相册，按钮上显示「正在保存 2 / 6」，结束只提示一次
- 相册授权：首次正常申请；之前拒绝过 → 弹窗引导「去设置」；单个文件失败不中断整批，结束时说明几个失败
- 所有错误提示走后端文案，前端只补网络层的一句「网络出了点问题，请重试」
- iOS 风格：大标题、留白、圆角卡片、系统蓝主按钮、底部安全区适配

---

## 已知限制（第一版刻意不做）

1. **私密内容识别不精确。** Instagram 对匿名请求把「私密」「已删除」「地区限制」「风控拦截」统一回 401/404，parth-dl 拿不到可区分的信号。代码里只有在返回文案明确出现「account is private」等字样时才提示「暂不支持私密内容」，其余情况统一提示「暂时解析失败，请稍后再试」。要精确区分必须登录，而登录不在 v1 范围内。
2. **不支持 Stories / Highlights / 主页链接**，识别到就直接给对应提示。
3. **CDN 边缘节点受网络影响。** Instagram 给的直链指向随机的 `scontent-xxx.cdninstagram.com` 边缘节点；本机如果通过代理/伪 DNS 访问，个别节点可能连不通（已加一次重试兜住抖动，实测通过）。2026-09-29 实测确认：同一图集里指向 `scontent-tpe5-1` 的两张图**稳定 502**，绕过后端直接请求同一个直链也一样连不上——是这台机器的网络到那个节点不通，不是代码问题；而且 parth-dl 每个条目只给一条直链，没有备选地址可退。部署到能正常直连 Instagram 的服务器后不受影响。
4. **媒体是整段读进内存再转发的**，默认单文件上限 120MB、并发 4（名额会一直占到文件发完为止，所以最坏内存 ≈ 4×120MB），用 `MAX_MEDIA_BYTES` / `MEDIA_MAX_CONCURRENT` 调。对个人自用足够，多人并发要改成边下边传。
5. **限流是单进程的**，多 worker 时各算各的；`SECRET_KEY` 不一致会导致 token 跨实例失效（这是有意的，见第 5 节）。
6. **token 30 分钟过期。** 解析完放着不保存，之后再点保存会提示「链接已失效，请重新解析」，重新点一次解析即可。
7. **没有下载历史/收藏/多任务队列**，一次只处理一条链接。
8. **iPhone 真机已验证通过**：单图、公开 Reels 视频（0:58 那条能正常播放）、5 图 + 1 视频混排图集，全部存进相册且顺序与 Instagram 一致。「预览」和「真机调试」两种方式都跑通了。
9. **走 Cloudflare 免费隧道会明显变慢**，实测同一张 186KB 图：本机直连 2.5 秒，走隧道 13.3 秒；6.4MB 的 Reel 走隧道要 107 秒（隧道吞吐只有 14~60 KB/s）。所以**在家一律用局域网地址**，隧道只在出门时开。
10. parth-dl 自身依赖 Instagram 的匿名接口，**接口一变就可能整体失效**——那时只需在 `resolvers/` 下加一个新实现，其他代码不用动。
11. **省流量档不缓存、不复用**：压缩只在内存里现做，同一条链接「先看预览」再「点下载」会各打一次 Instagram 直链、各压一次（一张约 0.1~0.4 秒 CPU）。加内存缓存能省掉这一轮，但会把媒体驻留在进程里的时间拉长，目前没做。
12. **网页版一张图片没有自己的超时和进度条**：隧道卡住时那一张就一直是灰块，最坏要等后端的 300 秒死线到期才变成「没加载出来」。整页只有解析有 45 秒超时。
13. **重启电脑后仍要起两个窗口**（后端 + 隧道），没做开机自启：免费隧道的随机域名每次都会变，`config.js` 那一行终究要人改，自动化省不掉这一步。省下来的一半已经做了——后端不用粘那串长命令，**双击 `backend\启动后端.bat`** 即可（参数写死在里面，不怕漏 `--no-proxy-headers`）。日志 `backend/server.log` 只追加、不清理，变大直接删。
14. **下载超时这件事，官方文档只说了一半。** 已查实（[微信官方《网络能力》](https://developers.weixin.qq.com/miniprogram/dev/framework/ability/network.html)）：
    - 默认超时 **60 秒**，文档**没写上限**；接口传的 `timeout` 优先于 `app.json` 的 `networkTimeout`。
      本项目两处都写了 600000（10 分钟），是因为隧道上一张 1.8MB 原图按实测 14~60KB/s 要四五分钟，60 秒必被掐断；
      **iOS 会不会把超过 60 秒的值截回 60 秒，文档没写、离线证不了**，只能真机看（要点写在
      `docs/superpowers/plans/2026-10-08-adversarial-review-2.md` 末尾的 6 条清单里）。
      即便被截，后果也只落在"那一张失败"，重试只补它，不会重复存。
    - **小程序切到后台后，5 秒内没结束的网络请求会被微信主动掐掉**（回调 `fail interrupted`）。
      所以"下载中途切走"必然失败，这不是服务器问题；界面上会直说「回到前台再点一次，只补没存下的那几个」。
      这也是名额占死那条 bug（2026-10-08 G1）在真机上最常见的触发姿势。
    - 官方还写了 `wx.request` / `wx.uploadFile` / `wx.downloadFile` 最大并发 **10** 个，本项目的 3 路并发离上限很远。

---

## 公网暴露的安全边界（2026-09-29 对抗性审查结论）

后端会通过隧道被陌生人访问，所以按"攻击者已知网址"的前提做过两轮逐项审查：2026-09-29 第一轮修掉 25 处缺陷
（后端 12 处、两端客户端 13 处）；2026-10-08 第二轮专门复查"上一轮之后新写的代码"和"照常用上几天会怎样"，
下表最后 10 行就是这一轮，测试 238/38 → 252/46。
**知情后仍然保留的取舍**（不是漏掉，是刻意不做）：

- **没有登录/口令。** 谁拿到网址谁就能用。这是"不给别人麻烦、也不为自己麻烦"的选择，代价是链接不要发到公开场合。
- **拿到媒体地址的人能解出 Instagram 直链。** token 正文只是 base64 + 签名，不是密文。能拿到 token 的人本来就是刚解析过这条帖子的人，所以不额外加密（要加密得引入新依赖）。
- **限流按人算，额度是解析 20 次/分钟、下载 300 次/分钟。** 超了统一提示"操作太频繁了"。
  解析另有一条 30 次/分钟的**本机总闸**（`RATE_LIMIT_PARSE_TOTAL_PER_MIN`）：访客各限各的，加起来照样能把
  这台机器的出口 IP 送进 Instagram 黑名单，而黑名单是主人自己和同事一起承担的。

已经堵上的，列在这里防止以后改回去：

| 位置 | 曾经的问题 |
|------|------------|
| `config.py` | `.env` 找错目录导致公网服务一直用源码里写死的密钥签 token；现在密钥过弱会直接拒绝启动 |
| `rate_limit.py` | 认 `X-Forwarded-For` 最左一跳 → 换假 IP 就能无限解析；现在只认 Cloudflare 写的 `cf-connecting-ip`，`limit=0` 由"全放行"改成"全拦截"，key 数量有硬上限 |
| `routes.py` | 解析没有并发上限，一个人就能把线程池占满连网页都打不开；现在超出返回 503 |
| `routes.py` | 下载名额只圈住"取"，慢客户端可以无限堆内存；现在名额占到文件发完 |
| `media_proxy.py` | 没有整请求死线，卡住的边缘节点能永久占名额；重试还会把名额再占一轮 |
| `media_proxy.py` | 字节嗅探是"前 12 字节里出现就算"，`{"BM":true}` 能冒充 PNG；现在按位置判断，且 `bytes=0-1` 这种短分片不再被误判成 415 |
| `parthdl.py` | parth-dl 换个字段类型就 500；现在统一降级成一句中文提示 |
| 两处客户端正则 | 编号超 15 位被默默截断 → 下到另一条帖子；现在整条不认，并补了左边界（`notinstagram.com` 不再被认成有效链接）和 `instagr.am` 支持 |
| `routes.py`（2026-10-08） | **手机传到一半退出微信，两次就把 2 个下载名额永久占死**，之后所有人点保存都只是转圈，非重启后端不可。释放改由 Starlette 必跑的 `background` 兜底（实测三次中断后占用归零），排队超过 20 秒给一句明确答复而不是无限挂着 |
| `media_proxy.py` | `?lite=1` 的解码+重编码跑在事件循环上：压一张 1.8MB 原图的时间里全站冻结（`/healthz`、别人的下载、页面文件都读不到）。现在挪进工作线程 |
| `image_lite.py` | 号称"压不动就原样返回、绝不报 500"，但 Pillow 的 `DecompressionBombError` 不是 `OSError`，穿透就是 500；而且 40MB 的上限只看**压缩后**的体积，几十千克的 PNG 谎报 1 亿像素照样给你解码成几百兆内存。现在先按像素数拒绝，动图不压成静帧，EXIF 旋转先转再压 |
| `main.py` | 请求体上限只看声明的 `Content-Length`，分块 POST 直接绕过——而 FastAPI 是在**限流之前**就把整个 body 读进内存的（实测 `routing.py:433` 早于 `:481`）。现在必须声明长度才收 |
| `parthdl.py` | 每次解析都新建 parth-dl 实例，等于它自带的 30 次/分钟计数器每轮归零、从来没生效过；现在按线程复用，另加 30 次/分钟的**本机总闸**（Instagram 按这台机器的出口 IP 记账，访客各限各的照样能把主人自己的 IP 打进黑名单） |
| `main.py` | 错误日志把整条 `/media/{token}/...` 写进 `server.log`，那段 token 解出来就是 Instagram 签名直链（日志里已经躺着一条过）；现在只记文件名 |
| 小程序页面 | 保存还在跑（隧道上要几分钟）时再点一次「开始解析」，界面就把「保存中」清掉 → 两批文件同时进相册、顺序错、报数只算最后那批；重试还会把已经存好的再存一遍（这些图是要喂 AI 的，全是重复）。现在名额只由保存自己管，重试只补剩下的 |
| `wx-mock.js` | 模拟把 `downloadFile` 的 `timeout` 参数吞了——**和上次 `filePath`/`tempFilePath` 是同一类坑**：删掉真实代码里的超时，46 条测试照样全绿，真机上超 60 秒的文件必挂。现在模拟会记录并真的执行它，预算按隧道实测吞吐定 |
| 两处验收脚本 | `live_http_check.mjs` 请求 `/media/not-a-real-token` 漏了文件名那一段，先撞上 404，于是**健康的后端也永远报「1 项失败」**；两份脚本的字节嗅探还漏了 PNG/WEBP。现在都跟后端同一套判断，并加了 `?lite=1` 实测 |


---

## 换解析引擎

```python
# app/services/resolvers/base.py
class InstagramResolver(ABC):
    def resolve(self, url: str) -> ResolvedMedia: ...
```

新增 `InstaloaderResolver` 后，只改 `factory.py` 里的 `create_resolver()` 一行。
API 层、媒体代理、限流、小程序都不需要动。

> 许可提醒：Instaloader 是 GPL-3.0，yt-dlp 是 The Unlicense/Public Domain 混合。引入前请确认整个仓库的许可策略，本项目当前刻意只依赖 MIT 的 parth-dl。

---

## 合规提示

仅用于下载**公开**内容并保存到**自己**的相册。Instagram 的服务条款原则上不允许自动化抓取，请自行承担使用风险，不要二次分发或商用。
