"""示例插件：/echo 内容"""

async def echo(ctx):
    args = ctx.args or []
    text = " ".join(args[1:]) if len(args) > 1 else ""
    await ctx.reply(text if text else "用法：/echo 内容")


COMMANDS = {
    "/echo": echo,
}
