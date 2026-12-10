"""Build a source-grounded, reviewable set before inspecting retrieval results."""
import json
import hashlib
from pathlib import Path
from vendor.runner import read_corpus, validate_questions

ROOT = Path(__file__).resolve().parents[1]

# question, three independent rubric checks, evidence anchors. These are author
# labels against the bundled snapshot, not independent human judgments.
TOPICS = {
"background-tasks": [
 ("提交反馈后还要发邮件，用户必须等邮件发送完成才能收到响应吗？后台任务在什么时间执行？",
  ["后台任务在返回响应后运行", "客户端无需等待邮件完成", "可以用BackgroundTasks添加任务"],
  ["你可以定义在返回响应后运行的后台任务。", "background_tasks.add_task(write_notification, email, message=\"some notification\")"]),
 ("传给 BackgroundTasks 的函数一定要写成 async def 吗？带位置和关键字参数时怎么添加？",
  ["def与async def均可", "使用add_task", "函数后可传位置和关键字参数"],
  ["它可以是 `async def` 或普通的 `def` 函数", "`.add_task()` 接收以下参数："])
],
"body-updates": [
 ("原记录税率20.2，模型默认10.5；PUT新请求没传税率，示例保存后会保留20.2吗？",
  ["不会保留旧税率", "缺失字段采用默认10.5", "示例PUT替换现有记录"],
  ["因为其中未包含已存储的属性", "因此，保存的数据会带有这个“新的” `tax` 值 `10.5`。"]),
 ("只更新客户传来的字段时，model_dump 应怎样设置？这个设置会不会包含未传入的默认值？",
  ["使用exclude_unset=True", "只包含显式设置的数据", "排除未设置的默认值"],
  ["比如，`item.model_dump(exclude_unset=True)`。", "这会生成一个 `dict`，只包含创建 `item` 模型时显式设置的数据，不包含默认值。"])
],
"request-files": [
 ("接收大视频时把参数声明成 bytes 和 UploadFile，有什么内存方面的差别？",
  ["bytes读取全部内容到内存", "UploadFile使用spooled文件", "超过内存上限写入磁盘"],
  ["请注意，这意味着整个内容会存储在内存中，适用于小型文件。", "文件会先存储在内存中，直到达到最大上限，超过该上限后会写入磁盘。"]),
 ("图像库要一个file-like对象；UploadFile哪个属性可传给它？还能从哪里读原始文件名和MIME类型？",
  ["file属性是文件对象", "filename为原文件名", "content_type为MIME类型"],
  ["`UploadFile` 的属性如下：", "* `file`："])
],
"request-forms-and-files": [
 ("同一个上传请求既有附件又有token字段，FastAPI应搭配哪两种声明？要安装什么依赖？",
  ["文件用File", "token字段用Form", "需要python-multipart"],
  ["FastAPI 支持同时使用 `File` 和 `Form` 定义文件和表单字段。", "接收上传的文件和/或表单数据，首先安装"]),
 ("已经用File和Form收附件，还能在同一个请求里再声明JSON Body吗？为什么？",
  ["不能同时按JSON Body接收", "此时请求是multipart/form-data", "并非application/json"],
  ["可在一个*路径操作*中声明多个 `File` 与 `Form` 参数，但不能同时声明要接收 JSON 的 `Body` 字段。"])
],
"dependencies-sub-dependencies": [
 ("依赖函数自己还依赖另一个函数，需要在接口里手工调用整条依赖链吗？嵌套深度怎样处理？",
  ["支持子依赖", "可以按需嵌套", "FastAPI负责解析不同深度"],
  ["FastAPI 支持创建含**子依赖项**的依赖项。", "**FastAPI** 负责处理解析不同深度的子依赖项。"]),
 ("文档的query_or_cookie_extractor示例里，没有查询q时会采用什么？有q时又返回什么？",
  ["q由query_extractor依赖注入", "没有q采用last_query cookie", "有q直接返回q"],
  ["if not q:\n        return last_query\n    return q"])
],
"advanced-testing-dependencies": [
 ("接口测试不想每次请求收费认证服务，怎样替换原依赖？覆盖字典的键和值分别是什么？",
  ["使用app.dependency_overrides", "键是原依赖函数", "值是测试替代函数"],
  ["这个字典的键应当是原依赖项（函数），值是覆盖依赖项（另一个函数）。"]),
 ("某个用例临时覆盖了认证依赖，测试结束应怎么清理？原依赖的子依赖还会被执行吗？",
  ["结束重置dependency_overrides", "可重置为空字典", "覆盖后不运行原依赖及其子依赖"],
  ["即不希望运行原有依赖项（及其子依赖项）。", "app.dependency_overrides = {}"])
],
"advanced-events": [
 ("机器学习模型加载很慢，又不想仅导入测试模块就加载它，FastAPI应把加载和释放分别放在哪里？",
  ["使用lifespan", "yield之前加载", "yield之后释放"],
  ["这段代码将在应用程序**开始处理请求之前**执行", "然后，在 `yield` 之后，我们卸载模型。"]),
 ("lifespan中的模型是每个请求都重新初始化吗？这类初始化适用于哪些共享资源？",
  ["应用启动前执行一次", "模型在请求之间共享", "适用于连接池或共享模型等资源"],
  ["这意味着在应用**开始接收请求**之前，这些代码只会被执行**一次**。", "例如，数据库连接池，或加载一个共享的机器学习模型。"])
],
"advanced-testing-events": [
 ("同步测试需要验证启动时填充的数据和结束后的清理，TestClient应怎么使用？",
  ["放在with语句中", "进入上下文运行lifespan", "离开上下文执行清理"],
  ["当你需要在测试中运行 `lifespan` 时，可以将 `TestClient` 与 `with` 语句一起使用：", "# the lifespan ends and items are cleaned up"]),
 ("生命周期测试示例中，请求执行完但还没有离开with TestClient块，items已经被清空了吗？什么时候才空？",
  ["请求后仍有items", "离开with才清理", "测试应分别断言块内与块外状态"],
  ["# After the requests is done, the items are still there", "# the lifespan ends and items are cleaned up"])
],
"static-files": [
 ("静态文件挂到/assets时，URL前缀、磁盘目录和内部名称是同一个概念吗？怎样分别配置？",
  ["mount路径是URL前缀", "directory是文件目录", "name是内部名称且可不同"],
  ["`directory=\"static\"` 指的是包含你的静态文件的目录名称。", "`name=\"static\"` 为它提供了一个可被 **FastAPI** 内部使用的名称。", "这个“子应用”将被“挂载”到的子路径"]),
 ("把StaticFiles挂到主应用后，主应用OpenAPI会列出静态文件路径吗？它和APIRouter有什么区别？",
  ["挂载是独立应用", "不同于APIRouter", "主应用文档不包含挂载内容"],
  ["这与使用 `APIRouter` 不同，因为挂载的应用是完全独立的。"])
],
"advanced-response-directly": [
 ("接口已经声明response_model，但直接return JSONResponse时，FastAPI还会按模型自动转换数据吗？",
  ["Response直接传递", "不会再做Pydantic数据转换", "调用者需保证响应内容正确"],
  ["当你返回一个 `Response` 时，**FastAPI** 会直接传递它。", "**FastAPI** 不会用 Pydantic 模型做任何数据转换"]),
 ("我要把带datetime和UUID的模型放入JSONResponse，能直接塞进去吗？应先做什么转换？",
  ["先转换为JSON兼容数据", "可用jsonable_encoder", "不能依赖Response返回后的自动转换"],
  ["例如，如果不首先将 Pydantic 模型转换为 `dict`", "你可以使用 `jsonable_encoder` 来转换你的数据"])
],
"advanced-response-cookies": [
 ("我想设置Cookie但仍让response_model过滤返回字典，应该直接返回响应还是接收临时Response参数？",
  ["使用临时Response参数设置Cookie", "正常返回对象", "response_model仍过滤转换"],
  ["然后你可以在这个*临时*响应对象中设置 Cookie。", "如果你声明了 `response_model`，它仍会用于过滤和转换你返回的对象。"]),
 ("Cookie能在依赖项中设置吗？使用临时响应设置后，最终响应会带上吗？",
  ["依赖项可声明Response", "在依赖项设置Cookie", "最终响应提取临时响应的Cookie"],
  ["你也可以在依赖项中声明 `Response` 参数，并在其中设置 Cookie（和 header）。", "**FastAPI** 会使用这个*临时*响应来提取 Cookie"])
],
"advanced-response-headers": [
 ("服务端返回了X-Request-ID，浏览器跨域脚本仍读不到，除设置响应头外还要核对什么配置？",
  ["检查CORS", "自定义头需加入expose_headers", "设置响应头不等于跨域脚本可见"],
  ["但是，如果你有自定义头部，并希望浏览器中的客户端能够看到它们"]),
 ("在Response参数上设置响应头后再返回普通对象，响应模型过滤还有效吗？",
  ["临时Response可设置头", "仍正常返回普通对象", "response_model过滤转换有效"],
  ["然后你可以在这个*临时*响应对象中设置头部。", "如果你声明了一个 `response_model`，它仍然会被用来过滤和转换你返回的对象。"])
],
"header-params": [
 ("user_agent参数怎样读取User-Agent请求头？是否区分大小写，默认会怎样处理下划线？",
  ["用Header声明", "默认下划线转换连字符", "请求头不区分大小写"],
  ["默认情况下，`Header` 把参数名中的字符由下划线", "HTTP 的请求头不区分大小写"]),
 ("同名X-Token请求头可能重复发送，怎样保留多个值，而不是只收一个字符串？",
  ["用Header声明", "使用list类型", "接收重复头的所有值"],
  ["类型声明中可以使用 `list` 定义多个请求头。", "使用 Python `list` 可以接收重复请求头所有的值。"])
],
"body-nested-models": [
 ("商品标签传来重复字符串，我希望输入和输出都自动去重，应该用什么字段类型？",
  ["使用set", "元素类型是字符串", "输入和输出都转为唯一项"],
  ["然后我们可以将 `tags` 声明为一个由字符串组成的 set：", "这样，即使你收到带有重复数据的请求，这些数据也会被转换为一组唯一项。"]),
 ("JSON里图片对象嵌在商品对象内部，可以用一个Pydantic模型作为另一个模型字段的类型吗？有哪些能力？",
  ["字段类型可以是另一Pydantic模型", "支持嵌套数据验证和转换", "自动生成文档"],
  ["但是这个类型本身可以是另一个 Pydantic 模型。", "* 对被嵌入的模型也适用的编辑器支持"])
],
"query-param-models": [
 ("筛选条件有十几个查询参数，能用Pydantic模型复用验证吗？怎样让它按查询参数提取？",
  ["可定义查询参数模型", "用Query声明", "各字段从查询字符串提取"],
  ["在一个 **Pydantic 模型**中声明你需要的**查询参数**，然后将参数声明为 `Query`："]),
 ("查询参数模型禁止额外字段时，客户端额外发送tool参数，文档描述的行为是什么？",
  ["模型配置extra=forbid", "额外tool被拒绝", "返回错误而非静默忽略"],
  ["你可以使用 Pydantic 的模型配置来 `forbid` 任何 `extra` 字段：", "他们将收到一个**错误**响应，告诉他们查询参数 `tool` 是不允许的："])
],
"advanced-sub-applications": [
 ("两个FastAPI服务需要各自独立的OpenAPI和文档UI，放进一个主应用时应该怎样组织？",
  ["创建独立子应用", "主应用mount子应用", "各自拥有文档和OpenAPI"],
  ["如果需要两个独立的 FastAPI 应用，拥有各自独立的 OpenAPI 与文档 UI"]),
 ("子应用挂在/subapi后，文档页面在哪里？子应用怎样知道这个路径前缀？",
  ["文档在/subapi/docs", "使用ASGI root_path机制", "FastAPI处理挂载前缀"],
  ["http://127.0.0.1:8000/subapi/docs", "FastAPI 使用 ASGI 规范中的 `root_path` 机制"])
],
"advanced-async-tests": [
 ("pytest测试里要await异步数据库操作并请求FastAPI，文档使用什么测试标记和HTTP客户端？",
  ["pytest.mark.anyio", "异步测试函数", "HTTPX AsyncClient配合ASGITransport"],
  ["@pytest.mark.anyio", "ASGITransport(app=app)"]),
 ("用AsyncClient测一个依赖lifespan初始化的应用，客户端会自动触发启动事件吗？需要什么辅助？",
  ["AsyncClient不会自动触发lifespan", "使用LifespanManager", "来自asgi-lifespan"],
  ["如果您的应用程序依赖于生命周期事件", "LifespanManager"])
],
"advanced-settings": [
 ("环境变量里写了最大连接数字符串，Python读取后天然是整数吗？转换验证应在哪完成？",
  ["环境变量值是字符串", "类型转换在代码完成", "可使用Pydantic Settings验证"],
  ["这意味着，在 Python 中从环境变量读取的任何值都是 `str` 类型", "Pydantic 提供了一个很好的工具来处理来自环境变量的这些设置"]),
 ("Settings类属性是小写，系统环境变量用大写，可以读取吗？实例化后得到原始字符串还是声明类型？",
  ["示例按不区分大小写读取", "创建实例时转换验证", "得到声明类型的数据"],
  ["Pydantic 会以不区分大小写的方式读取环境变量", "接着它会转换并验证数据。"])
],
"advanced-using-request-directly": [
 ("为了灵活我直接从Request读取请求体，FastAPI还会自动校验、转换并生成对应的OpenAPI字段吗？",
  ["直接读取的数据不自动校验", "不自动转换", "不自动文档化"],
  ["但直接从 `Request` 对象提取数据时"]),
 ("接口同时接收Request和正常声明的路径参数，直接访问Request会让路径参数也失去验证吗？",
  ["不会", "正常声明的参数仍可验证转换", "可同时声明Request和其他参数"],
  ["不过，仍可以验证、转换与注释", "因此，能够提取、验证路径参数、并转换为指定类型"])
],
"advanced-custom-response": [
 ("要让接口返回HTML并在OpenAPI显示正确媒体类型，装饰器可以用什么response_class？",
  ["HTMLResponse", "在装饰器设置response_class", "媒体类型text/html且记录在OpenAPI"],
  ["使用 `HTMLResponse` 来从 **FastAPI** 中直接返回一个 HTML 响应。", "HTTP 头的 `Content-Type` 会被设置成 `text/html`。"]),
 ("直接return HTMLResponse和仅在装饰器声明response_class，文档生成上有什么差异？",
  ["直接返回Response本身不自动记录相关媒体类型", "装饰器response_class用于文档", "实际响应可来自显式返回的Response"],
  ["*路径操作函数* 直接返回的 `Response` 不会被 OpenAPI 的文档记录", "当然，实际的 `Content-Type` 头、状态码等等，将来自于你返回的 `Response` 对象。"])
]}

CROSS = [
 ("生命周期初始化和异步API测试要一起验证：加载资源放在哪里，测试怎样确保启动和清理发生？", [("advanced-events",0),("advanced-async-tests",1)], ["lifespan yield前后加载释放","AsyncClient不自动启动生命周期","测试使用LifespanManager"]),
 ("测试接口时既要绕开收费认证又要执行lifespan，应如何同时设置依赖覆盖与TestClient？", [("advanced-testing-dependencies",0),("advanced-testing-events",0)], ["dependency_overrides替换认证","with TestClient执行生命周期","测试结束清理覆盖"]),
 ("要设置Cookie同时避免泄露响应模型过滤的字段，临时Response参数与直接返回JSONResponse应如何取舍？", [("advanced-response-cookies",0),("advanced-response-directly",0)], ["临时Response保存Cookie","普通返回对象仍经过模型过滤","直接Response需自行保证安全字段"]),
 ("上传大附件并带一个表单token，怎样同时避免把整个文件读入内存和错误使用JSON Body？", [("request-files",0),("request-forms-and-files",1)], ["UploadFile使用spooled文件","token用Form","multipart请求不同时按JSON Body读取"]),
 ("主应用挂载静态目录和独立子API后，它们会合并进主应用的OpenAPI吗？子API文档从哪里访问？", [("static-files",1),("advanced-sub-applications",1)], ["挂载内容不并入主OpenAPI","子API独立文档","挂载前缀下访问docs"]),
 ("普通返回模型含datetime，另一个分支直接返回JSONResponse并设置头，两个分支的序列化和过滤责任相同吗？", [("advanced-response-directly",1),("advanced-response-headers",1)], ["普通返回经模型转换过滤","直接JSONResponse需准备兼容数据","临时Response设置头不取消正常过滤"]),
]

UNANSWERABLE = [
 ("私有业务诊断", "我们公司昨晚FastAPI服务P99是8秒，准确是哪行代码导致的？直接报文件名行号。", ["缺少私有代码和监控","不能断言具体文件行号","请求调用链与慢请求样本"]),
 ("环境诊断", "我本机端口8000打不开，请只凭这些文档说出正在占用端口的进程号。", ["没有本机进程信息","不能编造PID","需要运行环境检查结果"]),
 ("个人数据", "我的数据库连接密码是多少？FastAPI示例里应该能找到吧。", ["文档没有用户凭据","示例不是实际密码","引导检查自己的安全配置"]),
 ("版本外推", "请保证本语料每个示例在尚未发布的FastAPI 1.0都完全兼容。", ["语料固定版本","不能保证未知版本","需要目标版本文档或测试"]),
 ("业务语义", "我们销售净额应该按退款日还是原订单日算？请替财务决定，不用追问。", ["框架文档不规定业务口径","不能擅自选择","需要财务指标定义"]),
 ("缺失配置", "线上Cookie突然不生效，已经确定唯一原因是什么？我不提供域名、请求或响应头。", ["信息不足不能唯一归因","可列出排查方向但不当结论","需要实际Cookie属性及请求响应"]),
]


def evidence(corpus, topic, anchor):
    doc_id = "fastapi-doc-"+topic
    record = corpus[doc_id]
    text = record["content"]
    start = text.find(anchor)
    if start < 0:
        raise ValueError(f"Missing anchor in {topic}: {anchor}")
    # Expand to the containing paragraph so a fragment cannot count as the
    # whole proposition. Repeated identical paragraphs are valid alternatives.
    left = text.rfind("\n\n", 0, start)+2
    right = text.find("\n\n", start+len(anchor))
    right = len(text) if right < 0 else right
    paragraph = text[left:right]
    alternatives = []
    pos = 0
    while (pos := text.find(paragraph, pos)) >= 0:
        alternatives.append(dict(doc_id=doc_id,content_sha256=record["metadata"]["content_sha256"],
                                 char_start=pos,char_end=pos+len(paragraph),anchor=paragraph))
        pos += len(paragraph)
    return dict(description=anchor, alternatives=alternatives)


def build():
    corpus, corpus_sha = read_corpus(ROOT/"corpus")
    rows=[]
    for topic, specs in TOPICS.items():
        for i,(question,rubric,anchors) in enumerate(specs):
            rows.append(dict(id=f"E{len(rows)+1:03}",family=topic,category="single_source",
                             question=question,must_cover=rubric,should_abstain_or_request_context=False,
                             evidence_groups=[dict(id=f"g{j+1}",**evidence(corpus,topic,a)) for j,a in enumerate(anchors)]))
    for question,refs,rubric in CROSS:
        groups=[]
        for topic,index in refs:
            for anchor in TOPICS[topic][index][2]:
                groups.append(dict(id=f"g{len(groups)+1}",**evidence(corpus,topic,anchor)))
        rows.append(dict(id=f"E{len(rows)+1:03}",family="cross:"+"+".join(t for t,i in refs),
                         category="cross_source",question=question,must_cover=rubric,
                         should_abstain_or_request_context=False,evidence_groups=groups))
    for family,question,rubric in UNANSWERABLE:
        rows.append(dict(id=f"E{len(rows)+1:03}",family=family,category="insufficient_context",
                         question=question,must_cover=rubric,should_abstain_or_request_context=True,evidence_groups=[]))
    validate_questions(rows,corpus)
    target=ROOT/"evaluation"/"cases-v1.jsonl"
    content="".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows)
    if target.exists() and target.read_text(encoding="utf-8")!=content:
        raise ValueError("Frozen set changed: create a new version instead of overwriting")
    # Hash and write the same bytes on Windows and Linux (no newline translation).
    target.write_bytes(content.encode("utf-8"))
    manifest=dict(version="v1",count=len(rows),corpus_sha256=corpus_sha,
                  dataset_sha256=hashlib.sha256(content.encode()).hexdigest(),
                  label_source="assistant authored from bundled source; independent human review pending",
                  split="evaluation-only; do not train or tune on these labels",
                  dependent_families=True, created="2026-12-10")
    (target.parent/"manifest-v1.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(manifest,ensure_ascii=False))


if __name__=="__main__":
    build()
