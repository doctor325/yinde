<div align="center">
  <img src="src/docs/assets/readme-cover.svg" alt="引得：中国历代典籍检索与出处核验" width="100%">
</div>

# 引得 Yinde

> 把每一个答案，落回原文的那一行。

引得是一个面向中国历代典籍的**本地检索与出处核验系统**：先把原始史料切分、校验、入索引，再在检索结果上做证据核对与可选的本地问答。答案必须带引用；证据不足时明确拒答。

**公开演示**：<https://doctor325.github.io/yinde/>
（静态站，使用项目自撰的演示数据，不含真实语料）

## 为什么是“引得”

“引得”是索引的旧称。项目围绕一条原则展开：

> **原始史料 > Parser > 数据库 > 检索 > AI**
>
> 宁可结构化程度低一点（`pending` / `unknown` / `raw`），也不要解析错原文。

因此这里没有“凭模型记忆回答历史”的捷径：检索结果保留卷、篇、原文块与字符偏移；问答只在证据包内生成，并逐条回到原文切片校验。

## 能做什么

- **标点本检索**：二十四史秦至明，按书名、卷次、篇名与原文检索，支持简繁与异体字形。
- **原文定位**：每条结果带来源版本、`oldid`、来源哈希与行内偏移，可展开上下文。
- **多路召回**：词面、语义、关系线索、明示篇章、引文旁证等候选合并，不另造没有出处的相关性。
- **证据包**：取前 5 条候选，按句读单元展开，超长时做有界节选，所有切片仍可回查。
- **本地问答**：Qwen3-4B 在本机运行；主张逐条引用，数量与多篇比较有确定性校验，证据不足则拒答。
- **桌面与网页**：同一套检索与前端，可跑在本机 API、静态站或 Windows 桌面壳里。

## 界面

![引得检索界面结构示意](src/docs/assets/readme-ui.svg)

上图是界面结构示意（非实际截图）：检索框、最近搜索、结果卡片与原文定位入口。实际界面以本地运行为准。

## 架构

![引得检索架构](src/docs/assets/readme-architecture.svg)

从语料、索引、五路检索、证据包到本地生成，每一层都保留来源定位；完整语料与模型不上传云端。

## 快速开始

### 在线演示

直接打开 <https://doctor325.github.io/yinde/>。公开站是纯静态模式，检索、结果块与提问都在浏览器里跑，数据来自 `src/frontend/data-demo/` 的自撰演示文本，用来展示完整交互，不是真实史书。

### 本地完整版

完整语料、索引与桌面运行时不随仓库分发（体积数十 GB）。在已准备完整数据的工作区：

```powershell
# 网页模式：在 src 目录启动只读 API + 前端
cd src
python -m api.main
# 浏览器打开 http://127.0.0.1:8600/
```

Windows 桌面入口：双击项目根目录的 `引得.lnk` 或 `启动引得.cmd`，也可运行 `desktop-dist/Yinde/Yinde.exe`。桌面版依赖本机 Python、Edge WebView2 Runtime 与项目内的完整语料，不能只拷贝 EXE 使用；构建说明见 [src/desktop/README.md](src/desktop/README.md)。

环境要求：Python ≥ 3.10；基础检索与 API 只用标准库。语义检索需要本地 ONNX 模型与依赖，本地问答需要 llama.cpp 与 Qwen3-4B 权重，二者都不入库。

## 语料范围与边界

- 覆盖二十四史所涉**秦至明**，当前不纳入清朝；并行政权分别处理。
- 本地接入 28 部书（24 部正史 + 4 部先秦文献），但 **8 部正史仍缺卷**，明史卷级审计暂为 `unknown`；缺卷保持 `partial`，未知保持 `unknown`，书目齐不等于正文卷次齐。
- 标点本书库已下载 3309 个页面，其中 3258 篇支持标点阅读；尚未全部纳入主全文与语义索引。
- 真实语料、数据库、索引与模型**不入库**；公开站只带自撰演示数据。数字文本未经逐字校勘，检索与问答不能替代学术校勘。
- 问答采用冻结题集与开发/留出分离的验收方式；少数样例通过不等于通用能力改善。

## 技术栈

| 层 | 实现 |
|---|---|
| 检索 | SQLite FTS5（trigram / bigram / LIKE 调度），纯 Python 标准库 API |
| 语义 | `bge-small-zh-v1.5`，FP32 ONNX，本机推理 |
| 问答 | Qwen3-4B Q4_K_M，llama.cpp，本地离线 |
| 前端 | 无构建的 vanilla JS 单页应用，中文界面 |
| 桌面 | PyWebView / Microsoft Edge WebView2 |
| 测试 | unittest、冻结召回基线、检索覆盖闸门与阶段验收记录 |

## 项目结构

```text
yinde/
├── corpus/            # 原始史料（只读，不入库）
├── src/
│   ├── search/        # 检索、证据管线、本地 RAG
│   ├── api/           # 只读 HTTP API + 静态前端
│   ├── frontend/      # 引得台（vanilla JS）
│   ├── desktop/       # Windows 桌面壳
│   ├── scripts/       # 语料构建、索引、静态站工具
│   ├── tests/         # 单元测试与召回基线
│   └── docs/          # 阶段报告、验收记录与 README 图像
├── desktop-dist/      # 本机桌面包（不入库）
└── README.md
```

## 文档

- [详细工程说明（src/README.md）](src/README.md)
- [检索与测试验收政策](src/docs/history_search_acceptance_policy.md)
- [标点本语料来源与核验](src/docs/punctuated_corpus_2026-10-25.md)
- [本地 RAG 新问句复查](src/docs/local_rag_generalization_2026-11-27.md)
- [语义检索使用说明](src/docs/semantic_local_usage.md)
- [Windows 桌面验收记录](src/docs/desktop_acceptance_2026-10-21.md)

## 许可

代码与项目自撰的演示数据以 [MIT License](LICENSE) 发布。Kanripo、维基文库等第三方语料的版权归原来源所有；本仓库不转分发真实语料，公开站也不包含真实语料正文。

## 致谢

感谢 Kanripo、维基文库及开源中文模型社区的工作。没有这些公开的整理本与工具，这个项目无法完成。
