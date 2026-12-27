# affinity
按人跨群/私聊共享的六级好感度系统：根据互动自动调整语气、亲疏与边界尺度，不向用户透露分数。

KIND: runtime

## 指令
无指令，自动运行

## 需要什么
- 无需额外配置。状态自动保存在插件目录下的 `affinity_data/affinity.json`，只使用标准库；也可调用 `prompt_section(uid)`、`get_status(uid)`、`apply_manual(uid, delta/score/level)` 与 `apply_special(uid, action)` 接入机器人提示词和控制台。
