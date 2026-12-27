"""示例插件：/hello 打招呼"""

async def hello(ctx):
    await ctx.reply("插件已正常工作！")


COMMANDS = {
    "/hello": hello,
}
