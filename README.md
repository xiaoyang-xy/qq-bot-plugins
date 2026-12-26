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

下载后默认关闭，需在机器人「插件」页手动开启。
