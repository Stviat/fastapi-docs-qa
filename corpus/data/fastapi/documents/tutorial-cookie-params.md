> 资料版本：FastAPI 0.165.1；原文：https://fastapi.tiangolo.com/zh/tutorial/cookie-params/；固定源码提交：1cdd87318767c3737a9d3afe8bea346f2892738a。

# Cookie 参数

定义 `Cookie` 参数与定义 `Query` 和 `Path` 参数一样。

## 导入 `Cookie`

首先，导入 `Cookie`：

代码来源：[docs_src/cookie_params/tutorial001.py](https://github.com/fastapi/fastapi/blob/1cdd87318767c3737a9d3afe8bea346f2892738a/docs_src/cookie_params/tutorial001.py)

```python
from typing import Annotated

from fastapi import Cookie, FastAPI

app = FastAPI()


@app.get("/items/")
async def read_items(ads_id: Annotated[str | None, Cookie()] = None):
    return {"ads_id": ads_id}
```
## 声明 `Cookie` 参数

声明 `Cookie` 参数的方式与声明 `Query` 和 `Path` 参数相同。

你可以定义默认值，以及所有额外的验证或注解参数：

代码来源：[docs_src/cookie_params/tutorial001.py](https://github.com/fastapi/fastapi/blob/1cdd87318767c3737a9d3afe8bea346f2892738a/docs_src/cookie_params/tutorial001.py)

```python
from typing import Annotated

from fastapi import Cookie, FastAPI

app = FastAPI()


@app.get("/items/")
async def read_items(ads_id: Annotated[str | None, Cookie()] = None):
    return {"ads_id": ads_id}
```
**提示（note | 技术细节）**

`Cookie` 、`Path` 、`Query` 是**兄弟类**，都继承自共用的 `Param` 类。

注意，从 `fastapi` 导入的 `Query`、`Path`、`Cookie` 等对象，实际上是返回特殊类的函数。


**提示（note | 注意）**

必须使用 `Cookie` 声明 cookie 参数，否则该参数会被解释为查询参数。


**提示（note | 注意）**

请注意，由于**浏览器会以特殊方式并在幕后处理 cookies**，它们**不会**轻易允许**JavaScript**访问它们。

如果你前往位于 `/docs` 的**API 文档界面**，你可以看到你的*路径操作*中有关 cookies 的**文档**。

但即使你**填写了数据**并点击 "Execute"，由于文档界面依赖于**JavaScript**工作，cookies 也不会被发送，你会看到一个**错误**消息，好像你没有填写任何值一样。


## 小结

使用 `Cookie` 声明 cookie 参数的方式与 `Query` 和 `Path` 相同。
