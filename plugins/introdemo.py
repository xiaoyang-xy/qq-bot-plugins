"""临时测试插件（验证介绍功能）"""

async def hi(ctx):
    await ctx.reply("hi")

COMMANDS = {"/introdemo": hi}
