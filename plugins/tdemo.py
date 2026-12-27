"""测试功能插件：/tdemo 回复一个招呼"""

async def hi(ctx):
    args = ctx.args or []
    tail = " ".join(args[1:]) if len(args) > 1 else ""
    await ctx.reply("tdemo 收到：" + tail)

COMMANDS = {"/tdemo": hi}
