# 评测记录与复算

[完整报告](../docs/05-评测方案与结果.md) · [内容记录](results/reading.jsonl) · [检索记录](results/retrieval.jsonl)

从仓库根目录运行 `python evals/recompute.py`，可在离线环境中复算 96 条内容任务与 200 条检索记录。脚本会检查样本编号、分母、片段交集、要点成绩和验收条件，再计算耗时、Token 与费用。

## 数据字典

| 文件 | 字段 | 含义 |
|---|---|---|
| reading | kind、id、book | 材料类型、篇目标识和书名 |
| reading | source、chars | 原文字数与通览正文字符量 |
| reading | status、calls、seconds | 生成状态、调用次数、成功生成耗时 |
| reading | hit、miss、output、tokens | 缓存命中输入、未命中输入、输出和总 Token |
| reading | scores、major_error、depth | 五要点评分、重大错误、深度判定 |
| reading | refs、support、passed | 定位结果、已评分支持度、最终合格 |
| retrieval | mode、id、unit、question | 策略、题号、阅读单元和问题 |
| retrieval | gold、retrieved、matches、recall | 金标片段、实际返回顺序、交集数、单题召回 |
| retrieval | correct、supported、status | 回答正确性、证据支持、评分状态 |

## 实验入口

- [内容实验](../scripts/reading_content_eval_48.py)按篇目读取材料、调用模型并记录判定。
- [固定题集](../scripts/reading_rag_eval_100.py)汇合既有题目与新增题目。
- [BM25 对照](../scripts/reading_rag_eval_followup.py)和[混合对照](../scripts/reading_rag_eval_hybrid.py)用于检索比较。
- [选篇与题目](reading-v2/)保留不同轮次的题集设计。早期 60 题协议对应第一轮实验，最终报告按 100 题计算。

复算读取已冻结的字段。重新生成内容与重新评分需要相应版本的原文、索引、模型配置和实验工作目录。公开记录采用篇目标识与片段标识，原书文件、向量库和模型凭据保留在本地。
