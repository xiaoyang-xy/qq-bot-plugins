# qq_forward_reader
展开 QQ 合并转发聊天记录：把转发节点整理成「谁: 说了什么」，连续同款消息折叠成 ×N，并限制条数与字数防止刷屏。

KIND: command

## 指令
- /expand_forward #消息id 按消息 id 展开已缓存的合并转发
- /expand_forward 转发内容 直接粘贴转发聊天记录进行整理展开
- /展开转发 同上

## 需要什么
- 仅用 Python 标准库，无需额外配置；按消息 id 读取时需在 `QQ_FORWARD_DIR`（默认插件运行目录下的 `qq-forwards`）放 `<消息id>.json` 转发节点缓存，或直接粘贴转发文本。
