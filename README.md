# qq-bot-plugins

小阳管家 QQ 机器人插件仓库。

## 插件列表
见 `plugins/index.txt`（每行一个插件名，不含 .py）。

## 插件格式
```python
COMMANDS = {
    "/hello": hello,
}

async def hello(ctx):
    await ctx.reply("插件已正常工作！")
```

## 插件介绍（App 里「介绍」按钮读取）
每个插件可以在 `plugins/<插件名>.md` 写一份介绍，App 的插件列表里点「介绍」会显示它。
推荐格式：
```markdown
# 插件名
一句话说明这个插件是做什么的。

## 指令
- /xxx 说明

## 需要什么
- 依赖/权限/cookie 等
```
如果没写 .md，App 会自动读取 .py 顶部的文档字符串（"""..."""）作为介绍，并列出 COMMANDS 里的指令。

下载后默认关闭，需在机器人「插件」页手动开启。
