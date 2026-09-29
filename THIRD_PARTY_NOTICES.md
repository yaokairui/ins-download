# Third-party notices

本项目依赖一个第三方解析库，许可如下。项目自身代码不复制任何 GPL 组件。

---

## parth-dl

- 用途：解析 Instagram 公开帖子 / Reels / 图集，返回媒体直链
- 版本：1.2.1（零第三方依赖）
- 主页：https://github.com/parthmax2/parth-dl
- PyPI：https://pypi.org/project/parth-dl/
- 许可：MIT
- 集成方式：仅通过其公开的包 API（`parth_dl.InstagramDownloader.get_info`）调用，
  封装在 `backend/app/services/resolvers/parthdl.py` 一个适配层里，未修改其源码。

```
MIT License

Copyright (c) 2025 Saksham Pathak (Parthmax)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

---

ADDITIONAL DISCLAIMER:

This software may interact with third-party services (Instagram) in ways that
could violate their Terms of Service. Users are solely responsible for ensuring
their usage complies with all applicable terms, laws, and regulations.
```

---

## 运行时依赖

| 组件 | 用途 | 许可 |
| --- | --- | --- |
| parth-dl 1.2.1 | Instagram 解析 | MIT |
| FastAPI / Starlette | Web 框架 | MIT |
| httpx | 媒体代理的上游 HTTP 客户端 | BSD-3-Clause |
| uvicorn | ASGI 服务器 | MIT |
| pydantic | 请求/响应模型 | MIT |
| pytest | 测试 | MIT |

微信开发者工具与微信小程序运行环境由腾讯提供，遵循其开发者协议。
