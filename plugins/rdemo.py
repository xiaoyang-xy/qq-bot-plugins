"""测试运行插件（无触发词，只打日志）"""

PLUGIN_KIND = "runtime"

async def on_message(message, text, group_id, sender, is_group):
    print("[RDEMO] 收到消息:", str(text)[:40])
