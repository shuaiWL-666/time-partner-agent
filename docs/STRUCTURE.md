# 代码导览

## 组织原则

参照老师 [LLMtools](https://github.com/shuaiWL-666/LLMtools) 的“不同功能有明确入口，说明文档与代码分开，共用依赖环境”方式。本项目的各功能服务于同一条时间管理流程，因此整理成 `time_partner` Python 包，按职责拆分。没有照搬老师独立演示脚本的全部功能。

## 按功能阅读

| 功能 | 目录 | 主要文件与职责 |
| --- | --- | --- |
| 对话与 Agent | `time_partner/agent/` | `time_conversation.py` 组织上下文与工具循环；`time_dialogue.py` 管理对话记录；`time_agent.py` 提供检索、排程和统计工具 |
| 计划与提醒 | `time_partner/planner/` | `time_schedule.py` 时间表；`time_calendar.py` 前端组件桥接；`time_calendar_write.py` 写入；`time_week_plan.py` 周计划；`time_reminders.py` 系统提醒 |
| 心得记录 | `time_partner/journal/` | `time_reflections.py` 卡片读写、编辑与展示；时间投入对比使用 `agent` 的统计结果 |
| 知识库 / RAG | `time_partner/knowledge/` | `time_rag.py` 切块与索引版本；`time_knowledge.py` 分类检索；`time_library.py` 后台资料管理 |
| 学习跟进 | `time_partner/learning/` | `goomuse_sync.py` 数据接入；`learning_monitor.py` 完成判断；`learning_worker.py` 独立后台；`learning_page.py` 管理页 |
| 界面 | `time_partner/ui/` | `app.py` 路由；`time_chat_page.py` 计划表与浮窗；`time_page.py` 后台；`model_settings.py` 统一配置；`usage_panel.py` 用量 |
| 公共服务 | `time_partner/shared/` | `core.py` 模型 API 与文本解析；`time_store.py` 个人数据库；`storage.py` 用量持久化；`model_credentials.py` 凭据；`usage.py` 用量计算 |

源文件名保留原有功能名称，以便对照历史实现。旧路径到新路径见 [module-map.json](module-map.json)。

## 资源与运行目录

| 目录 / 文件 | 内容 |
| --- | --- |
| `prompts/time_partner_prompt.md` | Agent 行为规则，不替代用户上传的 LMI 知识资料 |
| `assets/calendar/index.html` | 时间表网页组件、拖动与选择交互 |
| `assets/floating-agent.js` | 浮窗拖动和缩放 |
| `native/macos/` | Swift 钥匙串 / 提醒桥接源文件 |
| `scripts/` | 编译本机桥接、导出恢复私人数据 |
| `tests/` | 使用临时数据的回归检查，不是用户研究数据 |
| `.local/time-agent/` | 本机时间管理 SQLite、资料原文、索引和学习跟进记录，不上传 |
| `.local/chatbox.sqlite3` | 沿用旧版路径保存用量；历史表保留，不删除旧记录 |
| `.venv/` | 项目环境，不上传 |

`time_partner/paths.py` 从自身位置推导仓库根目录。移动源码不改变数据目录、凭据账户标识或前端资源路径。

## 入口与进程

- `python3 bootstrap.py`：安装并启动；`streamlit run app.py`：已有环境下直接运行。
- `app.py` 使用 `runpy` 执行 UI，确保 Streamlit 每次交互重新运行页面，而非只在首次导入时运行。
- 学习跟进用 `python -m time_partner.learning.learning_worker` 在仓库根目录启动，沿用原来的 Unix socket / RPC。
- `python3 setup_macos.py --reminders`、`python3 data_transfer.py ...` 保持原命令；实现位于 `scripts/`，也可用 `python -m scripts.data_transfer --help`。

## 本次提交范围

只包含时间管理 Agent 所需功能。音乐 / MIDI MCP、GLM-OCR 独立实验、通用聊天与搭建顾问课堂演示未包含在当前版本；原设备完整应用未改动。已公布的 Git 历史保留，本次通过普通提交更新当前目录，不重写历史。
