# FastAPI 文档问答

用中文提问，从 FastAPI 文档、源码和历史 Issue 中查找依据。系统在本机检索相关片段，交给 DeepSeek 生成带引用的回答。遇到遗漏或疑点，可以按编号查看原文，也可以复核刚才的回答。

[快速开始](#快速开始) · [查资料与核对引用](#查资料与核对引用) · [检索与审核](#检索与审核) · [评测结果](#评测结果) · [已知限制](#已知限制) · [离线复现](#离线复现) · [开发与许可](#开发与许可)

![FastAPI 文档问答首页，左侧可查问答记录和知识库，中间可输入问题、选择模型](docs/home.png)

## 一次检索实例

> 路由把 `response_class` 设成 `RedirectResponse`，函数只返回目标网址，没指定状态码。客户端默认会收到 302 吗？

**默认返回 307。** 这道题的难点在于，搜索“状态码”能找到很多相关段落，却可能漏掉决定默认值的响应类。

在 [N004 的检索记录](evaluation/adaptive/retrieval.jsonl#L56)中，首轮找到的 12 个片段都没提到 `RedirectResponse`。系统在其余候选里发现了这个类名，于是重排 12 个候选并追加 3 个片段。第一条新增证据 `S13` 就包含[默认状态码的说明](corpus/data/fastapi/documents/advanced-custom-response.md#redirectresponse)。

这次检索从 53 ms 增至 1,134 ms。为减少不必要的等待，系统只在发现缺失标识符、两路检索分歧等信号时才做额外重排。

## 快速开始

在 Windows 上安装 **64 位 Python 3.11 或 3.12**，建议至少有 8 GB 内存和 6 GB 可用磁盘空间。[下载源码 ZIP](https://github.com/Stviat/fastapi-docs-qa/archive/refs/heads/main.zip) 并解压，在项目根目录打开 PowerShell。

```powershell
.\setup.cmd
.\start-adaptive.cmd
```

首次安装会创建 `.venv`，下载依赖和两个检索模型。中断后可重新运行 `setup.cmd`。以后只需执行 `.\start-adaptive.cmd`。

按提示输入自己的 DeepSeek API Key。输入不会回显，密钥仅用于本次会话。也可事先设置环境变量 `DEEPSEEK_API_KEY`。这条启动命令仅检索内置的 106 份公开资料，不读取 `.env`、个人上传文件或历史问答。首次提问会构建索引，之后复用公开资料的向量缓存。

> **数据与费用**　生成回答时会向 DeepSeek 发送问题和命中的公开片段。审核和修订还可能发送初答、补充原文和审核意见。API 调用会产生费用，请勿在问题中输入密钥或私人信息。只想验证结果，可直接[离线重算](#离线复现)。

| 命令 | 作用 | API 请求 |
| --- | --- | ---: |
| `/auto` | 默认模式。按需补检，先展示初答，触发风险条件后再复核 | 每题 1–4 次，含初答 |
| `/fast` | 跳过候选重排与自动审核。也可用 `.\start-adaptive.cmd --fast` 启动 | 每题 1 次 |
| `/check` | 复核最近一份未审核的初答。复用初答，已尝试审核的回答不会重复提交 | 最多追加 3 次 |
| `/source S13` | 查看本题第 13 条证据的来源与原文。实际编号以本题为准 | 0 次 |
| `/help` · `/exit` | 查看帮助或退出 | 0 次 |

## 检索与审核

1. **混合检索**　[BGE 向量检索和 BM25](adaptive_qa/deepseek_qa.py)各取最多 20 个候选，用 RRF 融合排名。取前 5 个片段，补上前后相邻段落并去重。比较多个 URL 路径时，还会查找同时包含这些路径的原文。
2. **按需重排**　[检索模块](adaptive_qa/adaptive.py)根据复合条件、两路排名的重合度和缺失标识符判断是否需要补检。触发后用 MiniLM 重排最多 12 个候选，取前两名并补邻段，合计最多追加 3 块。重排失败时保留首轮证据。
3. **生成与复核**　先显示初答。[审核模块](adaptive_qa/checks.py)发现引用越界、标识符缺少出处或回答可能自相矛盾时，向 `deepseek-flash` 并行发起两次检查。一路核对遗漏、条件和矛盾，另一路核对出处、引文和代码。需要时可补查原文，独立重答后标记为待复核。

## 查资料与核对引用

按原样输入上面的重定向问题，再输入 `/source S13`，可以核对 `RedirectResponse` 的默认状态码。证据编号按检索结果的顺序分配，其他问题请按回答中的实际编号查阅。

**查找文档**　运行 [`start.cmd`](start.cmd)，打开[本地页面](http://127.0.0.1:8000)，点击左下角的 **FastAPI 知识库**。搜索“查询参数”，选中 `DOC-079`，右侧就会显示《查询参数和字符串校验》的正文和来源。浏览资料无需密钥。

![在知识库搜索查询参数并打开 DOC-079](docs/library.png)

**查看引用**　要核对列表参数何时需要显式声明 `Query`，点击回答中的 `S2`。下图使用手写示例演示点击位置。

![回答末尾的 S2 引用按钮](docs/answer-link.png)

**对照原文**　引用面板会显示对应的代码和说明。图中手动选中的一行解释了省略 `Query` 的后果，列表参数会被解释为请求体。

<img src="docs/citation.png" width="520" alt="引用面板中的列表查询参数代码和 Query 声明说明">

<details>
<summary>知识库配置、上传与记录保存</summary>

- 使用知识库内的问答功能前，运行 `configure.cmd` 将服务地址和自己的密钥保存在本机 `.env`。提问会将命中的片段发给所配置的模型服务，片段可能来自个人上传的文件。
- 支持上传 Markdown、TXT 和常见源码。每份最多 2 MiB 和 20 万字符，总计最多 200 万字符。增删资料会重建索引。
- 问答和上传正文保存在 `state/history.sqlite3`。移出资料后，历史记录和快照中可能仍有原文。请勿分享 `.env`、`state/` 或未经检查的导出文件。

</details>

## 评测结果

从 FastAPI 0.165.1 的 96 篇文档、5 个源码文件和 5 条历史 Issue 摘要中，共切出 **1,167 个文本块**。下表比较 `/fast` 和 `/auto`。对一道可答题，只有在生成初答前找齐全部标注证据组，才计为完整覆盖。

| 题集 | 快答完整覆盖 | 自适应完整覆盖 | 触发重排 | 平均检索耗时，快答 → 自适应 |
| --- | ---: | ---: | ---: | ---: |
| 原有 52 题 | 42/46（91.3%） | **44/46（95.7%）** | 20/52 | 50 → 484 ms |
| 新增 16 题 | 9/13（69.2%） | **11/13（84.6%）** | 9/16 | 54 → 788 ms |

9 道资料不足题计入耗时与触发次数，覆盖率分母仅含 59 道可答题。耗时来自预热后的 CPU 检索，排除模型生成与审核。新增题中有 9 道触发重排，中位检索耗时从 53 ms 增至 1,126 ms。

[DeepSeek 分阶段实测](evaluation/adaptive/audit-counts.json)涉及 30 道题，包含提示词调整、针对性复测和启动检查，共发出 123 次请求。最终审核提示尚未全量复测。**表中统计的是检索证据的完整性，回答准确率仍待独立评估。**

## 已知限制

| 限制 | 实测发现 | 使用建议 |
| --- | --- | --- |
| 证据仍可能缺失 | 自适应检索后，E023、E043、N008、N009 仍缺标注证据。[N009](evaluation/adaptive/cases-new.jsonl#L9) 同时涉及表单编码和测试客户端的传参方式。 | 按结论逐条查引用。只找到编码说明时，单独查找 `TestClient` 提交表单的示例。 |
| 修订可能扩大适用范围 | [N008](evaluation/adaptive/cases-new.jsonl#L8) 要隐藏一个接口和另一接口的单个参数，修订稿却将设置扩大到整个路由器。补查原文后生成的新稿仍待复核。 | 分别核对路径操作和 `Query` 上的 `include_in_schema`，确认设置影响的对象。 |
| 审核可能漏错 | 两路检查使用同一个模型。[E019](evaluation/cases-v1.jsonl#L19) 中，初答把响应转换规则说得过于宽泛，两路都没指出这个问题。 | 对照源码区分直接返回 `JSONResponse` 和返回普通数据这两种情况。 |
| 速度和费用随问题变化 | 额外重排会增加本机耗时，审核和修订最多再发 3 次模型请求。 | 需要快速查阅时用 `/fast`，有疑问再用 `/check`。看到“审核未完成”时请自行核查原文。 |

内置资料固定在 FastAPI 0.165.1，历史 Issue 仅含摘要。遇到版本差异请核对同版本源码。每个新问题都独立检索，提问时应写清对象、版本和相关配置。

## 离线复现

在项目根目录运行，无需 API Key。第一条只需 Python 标准库，第二条需先用 `setup.cmd` 安装模型。

```powershell
# 按公开记录校验原文位置、哈希和覆盖统计
python -m evaluation.adaptive.rescore

# 重新检索 68 题，比较每题的片段顺序与触发记录
.\.venv\Scripts\python.exe -m evaluation.adaptive.benchmark
```

第二条命令输出的 `different_from_snapshot` 为空列表时，说明本次检索与记录一致。具体耗时会随机器变化。

[评测方法与失败案例](evaluation/adaptive/README.md) · [原题](evaluation/cases-v1.jsonl) · [新增题](evaluation/adaptive/cases-new.jsonl) · [逐题记录](evaluation/adaptive/retrieval.jsonl) · [统计汇总](evaluation/adaptive/summary.json)

## 开发与许可

- [问答流程](adaptive_qa/ask.py) · [请求上限与响应校验](adaptive_qa/review.py) · [检索实现](vendor/runner.py) · [本地服务](backend/) · [界面](src/)
- 安装后运行 `.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v` 执行离线测试。修改界面后使用 `npm ci` 和 `npm run build` 重新构建。
- 本项目供本机单人使用，缺少账号和用户隔离。请勿把本地服务暴露到公网。若默认端口被占用，可以在启动前设置 `ATLAS_PORT`。
- [早期检索对照](evaluation/README.md) · [可靠性实验](docs/optimization-round2-20261210.md) · [验收记录](docs/closeout-20261210.md) · [反馈问题](https://github.com/Stviat/fastapi-docs-qa/issues/new)

本项目与 FastAPI 官方无隶属关系。项目自身尚未指定许可证，FastAPI 文档和源码采用 [MIT](corpus/FASTAPI_LICENSE.txt)。另见[资料来源](corpus/NOTICE.md)、[第三方声明](THIRD_PARTY_NOTICES.txt)和[依赖许可证](THIRD_PARTY_LICENSES.txt)。
