# 时间伙伴系统结构

```mermaid
flowchart TD
    User[用户：目标、任务、实际投入、心得] --> UI[计划表 / 心得卡 / 浮动对话]
    UI --> Context[对话上下文与选中任务]
    Context --> LLM[模型：理解、分析、选择工具]
    Prompt[行为提示词] --> LLM
    LLM --> Tools[应用内工具分发]
    Tools --> Plan[规则：日期、优先级、冲突与计划版本]
    Tools --> Retrieve[RAG：分类检索与出处]
    Tools --> Review[统计：计划与实际、周期对比]
    Plan --> DB[(SQLite：目标、计划、实际、对话、心得)]
    Review --> DB
    Upload[上传时间管理与学习资料] --> Chunk[解析 / 切块 / 重叠 / 索引版本]
    Chunk --> KB[(原文、片段、向量索引)]
    Retrieve --> KB
    KB --> Result[工具结果与引用]
    DB --> Result
    Result --> LLM
    LLM --> UI
    DB --> Bridge[Mac 提醒事项桥接]
    Bridge --> Phone[iCloud / iPhone 提醒]
    Goomuse[Goomuse 练习记录] --> Worker[独立学习跟进进程]
    Worker --> DB
    Worker --> Bridge
```

模型负责自然语言判断与解释；程序负责确定的校验和执行；数据库保存真实状态。工具执行结果返回模型后，再向用户呈现结果。RAG 只在调用资料工具时参与，并不意味着每句话都检索。

本版本工具在 Python 应用内部调用，没有独立 MCP 服务器。远端模型使用用户配置的 API；语义向量由可选的本机 Ollama / bge-m3 提供。主界面使用 Streamlit，时间表是独立 HTML / JavaScript 组件，浮窗交互由 JavaScript 补充。

课程目的与评阅步骤见 [ASSIGNMENT.md](ASSIGNMENT.md)。
