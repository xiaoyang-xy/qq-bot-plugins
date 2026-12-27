"""示例插件：/time 返回当前时间"""
import datetime


async def time_now(ctx):
    t = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    await ctx.reply("现在时间：" + t)


COMMANDS = {
    "/time": time_now,
}
