"""示例插件：/hello"""
COMMANDS = {
    "/hello": hello,
}

async def hello(ctx):
    await ctx.reply("插件已正常工作！")
