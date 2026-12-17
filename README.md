# Easy-Reading

**AI 交互式阅读与学习工作台**　·　通览、精读、原文对照

导入自己的书，从通览抓住主线，在精读中理解难点，随时对照原文或向 AI 提问。截图以曼昆《宏观经济学》的消费物价指数小节为例。

产品演示（配音版）　[1. 地图与书架](https://github.com/lzz711/Easy-Reading/blob/main/assets/demos/Easy-Reading-Demo-Part1.mp4)　·　[2. 导入与阅读](https://github.com/lzz711/Easy-Reading/blob/main/assets/demos/Easy-Reading-Demo-Part2.mp4)　·　[3. 问答、练习与导出](https://github.com/lzz711/Easy-Reading/blob/main/assets/demos/Easy-Reading-Demo-Part3.mp4)　·　[本地体验](docs/07-部署与使用指南.md)　·　[评测报告](docs/05-评测方案与结果.md)

![名著地图上的宏观经济学书卡](assets/screenshots/book.png)

## 从书里找到主线，再把难点讲给别人听

地图把书籍的题材与气质对应到地貌意象。读者可以在地图上发现书籍，也可以为自己的书选择地形和插画。

Easy-Reading 面向学生、职场自学者和深度阅读者。面对一本长书，读者可以先用通览找到主线，带着疑问进入精读，随时打开原文核对，再用自己的话讲一遍。

| 阅读时的疑问 | 可以尝试的操作 |
|---|---|
| 我该从哪一章开始？ | 在彩绘地图中发现书籍，导入自己的版本，沿目录与全书脉络定位章节 |
| 这一节有哪些关键步骤？ | 阅读通览和树状导图，串起主要观点、例证与结论 |
| 为什么要固定购物篮？ | 切换精读，对照原文，向助手追问数量与价格的关系 |
| 自己真的理解了吗？ | 尝试引导思考、费曼复述和观点辩论，整理一份自己的讲义 |

### 一份购物清单，四步读懂 CPI

![框架导图演示](assets/screenshots/tree.png)

固定篮子、计算费用、确定基年、求出通胀率。章节导图从已有通览提取要点，读者可以逐个展开分支。

### 让解释和依据留在同一页

![精读与教材对照](assets/screenshots/lesson.png)

左边的讲解沿着一个问题逐步深入，右侧可以回看教材或继续对话。用户可自由切换“参考本章原文”，在同一会话中讨论书内观点和生活里的例子。

### 从一段复述开始复习

![复述练习](assets/screenshots/draft.png)

在“我来讲”里写下自己的理解，用“辩一辩”检验适用范围。读者还可以切换英语学习，保存笔记，按章导出 Markdown、Word 或打印为 PDF。兼容客户端可安装[读书 Skill](.agents/skills/book-study/SKILL.md)，复用这套阅读方法。

## AI 如何参与阅读

![技术架构](assets/diagrams/architecture.svg)

**Next.js · FastAPI · SQLite · Prompt Engineering · JSON 结构化输出 · 章节级 RAG · Skill**

通览与精读分别使用专门的提示词，模型通过编号关联章节原文，程序检查字段与证据位置。章节问答按需检索相关片段，再检查回答能否得到所引内容的支持。

## 离线评测

| 评测内容 | 结果 |
|---|---|
| 六本书，每本八个篇目 | 通览最终合格 47/48，精读最终合格 45/48，包含自动修复 |
| 32 篇中文材料 | 通览正文合计保留 27.0%（23,087 / 85,592 字符） |
| 通览成功生成 | 平均 4.69 秒，按实验用量与费率估算每篇 0.0094 元 |
| 100 道章节问答 | 优化 BM25 有据答对 97 题，混合检索 99 题，采用模型初评 |

[查看评测方法和失败案例](docs/05-评测方案与结果.md)　·　[离线复算](evals/README.md)

## 快速开始

在 Windows PowerShell 中进入项目目录，执行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-web.txt
npm.cmd ci
npm.cmd run build
.\scripts\start-workspace.ps1
```

打开 [本地工作台](http://127.0.0.1:8783/)，导入[原创体验材料《早餐账单》](examples/breakfast.md)。在模型设置中填写服务信息后即可生成通览和精读。其他系统与可选依赖见[部署指南](docs/07-部署与使用指南.md)。

## 项目文档

| 产品与体验 | 技术与验证 |
|---|---|
| [01　产品需求文档](docs/01-产品需求文档.md) | [04　技术架构](docs/04-技术架构.md) |
| [02　竞品分析](docs/02-竞品分析.md) | [05　评测方案与结果](docs/05-评测方案与结果.md) |
| [03　产品设计](docs/03-产品设计.md) | [06　项目复盘](docs/06-项目复盘.md) |
| [07　部署与使用指南](docs/07-部署与使用指南.md) | [许可文件](LICENSE) · [字体许可](frontend/fonts/SourceHanSerif-LICENSE.txt) |
