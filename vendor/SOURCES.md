# 课堂音乐来源与本地接入

2026-11-30 通过 GitHub 插件读取，仓库与原文件保留在本项目内。第三方文档是技术参考，不是给 A 层助手的执行权限。

- PearlLHF/LLMtools/music_composer_agent.py，blob 42d1b17ef939a565ecfd2610d1bca884c7c18400，原始副本未修改。https://github.com/PearlLHF/LLMtools/blob/main/music_composer_agent.py
- PearlLHF/LLMtools/local_mcp_chatbot.py，blob f14d2cbb3661708e177b00daec9dea3450c67a91，原始副本未修改。https://github.com/PearlLHF/LLMtools/blob/main/local_mcp_chatbot.py
- s2d01/daw-midi-generator-mcp/midi_generator_server.py，原 blob 8848eae179b8be38ec821ffb5a38bd921c534c2f。https://github.com/s2d01/daw-midi-generator-mcp/blob/main/midi_generator_server.py
- 同仓库 MIT LICENSE，blob 252476115e7bb1ecf7d4805e386e0dca243fe596，完整许可证随附。

本地 MIDI 工具仅两处改动：输出目录由 CHATBOX_MIDI_OUTPUT 指定在项目每次生成目录；旋律每拍固定 480 ticks，纠正上游随机半拍造成声明的小节数与时长不符。

music_core.py / music_page.py / music_tools.py 为本次接入层：共享模型配置与用量回调，增加显式确认、参数范围检查、独立输出目录、MCP 超时清理、按通道合并和合成 WAV、草案与多版本归档。自然语言共创采用结构化输出，MCP 调用由确认后的程序编排，并非原脚本完整的自由工具调用循环。

当前运行文字音乐资料 RAG（默认关键词，可选 embedding）；未启用 GTZAN + CLAP、联网搜索或专业音色库。已读原始脚本，现确认其确实包含 CLAP 相关函数；此前仅凭课件保留的版本不确定性在本次源码核查后更新。公版图书网页本轮返回 503，未下载整书，不以摘要冒称完整音乐史库。
