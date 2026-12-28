# QQ 语音识别
本地语音识别支持：把语音音频转成文字并缓存识别结果，识别工具或模型缺失时明确退回「[语音]」占位，绝不假装听懂。

KIND: runtime

## 指令
无指令，自动运行

## 需要什么
- 需本机安装 `ffmpeg` 并配置环境变量 `QQ_VOICE_ASR_COMMAND`（命令需包含 `{in}` 输入 wav 与 `{out}` 输出 txt，如本地 sherpa-onnx / faster-whisper 封装脚本）；可选 `QQ_VOICE_CACHE_DIR` 指定缓存目录。未配置时语音消息保持占位，不影响文字聊天。
