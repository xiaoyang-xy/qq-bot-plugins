# qq_file_reader
读取 QQ 聊天里发来的文件：支持文本、Word(.docx)、Excel(.xlsx)、PPT(.pptx)、PDF、RTF、EPUB、ZIP/tar 等格式，提取文字并给出摘要。

KIND: command

## 指令
- /read_file 文件名 读取指定已收文件的内容（也支持说「看看这个文件」自动按文件名查找）
- /read_file list、/已收文件 列出已接收的文件

## 需要什么
- 需要把 QQ 收到的文件放到接收目录（可用环境变量 `QQ_RECEIVED_DIR` 指定，默认是插件运行目录下的 `qq-received`）；仅用 Python 标准库，无需额外配置。
