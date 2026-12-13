# Easy-Reading Web 架构与启动

**技术栈**　Next.js · FastAPI · SQLite｜Prompt Engineering · JSON 结构化输出 · 章节级 RAG · 读书 Skill

| 层 | 实现 |
| --- | --- |
| 页面入口 | Next.js App Router 在构建时渲染阅读工作台页面，浏览器加载已有交互模块 |
| 同源访问 | Next.js 将 `/api/*` 和 `/downloads/*` 转发到本地 FastAPI |
| 后端 | FastAPI 声明路由，处理 JSON、流式问答、PDF、音频和导出，调用已有 Python 阅读服务 |
| 数据 | SQLite 和本地文件继续保存原文、笔记、会话、索引和生成缓存 |

Next.js 负责页面入口、资源和应用构建。现有阅读面板采用渐进式迁移，地图、导览、英文阅读和对话沿用原来的 JavaScript 模块。FastAPI 将接口与工作区逻辑分开，可通过 OpenAPI 查看接口并调试。SQLite 适合单人本地读写，沿用已有表结构与文件路径。

## 启动

在项目根目录执行。验证环境使用 Python 3.14 和 Node.js 24。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-web.txt
npm.cmd ci
npm.cmd run build
.\scripts\start-workspace.ps1
```

打开 **http://127.0.0.1:8783/**。FastAPI 文档位于 **http://127.0.0.1:8784/docs**。开发时可加上 `-Dev` 使用 Next.js 开发服务。

使用 -Workspace 指定已有本地书库目录。切换服务前关闭旧服务，浏览器使用同一地址时可恢复原有浏览偏好。

也可以分别启动两个服务。

```powershell
# 终端一
.\.venv\Scripts\python.exe -m educator.web --api-only --port 8784
# 终端二
npm.cmd start
```

默认 API 地址为 `http://127.0.0.1:8784`。自行调整 API 地址时，在执行 `npm run build` 前设置 `EDUCATOR_API_ORIGIN`。FastAPI 的同源访问通过 `EDUCATOR_UI_ORIGIN` 识别前端地址。默认服务面向本地个人工作区。

## 验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
npm.cmd test
npm.cmd run build
```

后端测试向真实 FastAPI 服务发送请求，覆盖资料导入、PDF 分段读取、模型设置、缓存和问答进度流。原有离线模型指标对应当时的评测版本，框架迁移的验证使用软件回归测试。

## 面试选型

**Next.js｜前端入口。** 统一页面与构建方式，浏览器从同一地址打开页面和调用接口，方便将图书地图和阅读工作台放在同一个应用内。

**FastAPI｜接口契约。** 以明确的 API 路由暴露资料导入、生成与对话，复用 Python 文档解析、RAG 和评测代码，并支持文件和进度流。

**SQLite｜本地状态。** 个人书库、笔记、历史和缓存可继续在同一台机器使用，降低迁移及启动成本。
