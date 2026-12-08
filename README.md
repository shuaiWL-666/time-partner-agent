# 时间伙伴 · Time Partner Agent

面向个人学习的时间管理 Agent。通过对话明确目标，把安排保存到可拖动的计划表，记录真实投入，并在复盘中对比计划与结果。

**本仓库只呈现时间管理项目。** 老师可从[课程说明](docs/ASSIGNMENT.md)了解作品，从[代码导览](docs/STRUCTURE.md)阅读实现，从[系统结构](docs/ARCHITECTURE.md)了解模型、规则与数据库的分工。

## 功能

- **目标与计划**：对话澄清阶段目标，日 / 周 / 月计划表，分类颜色、A–C 重要性和同级优先顺序；拖动调整时间。
- **执行与跟进**：实际用时记录，可选 Goomuse 学习记录同步与 Mac / iCloud 提醒。
- **复盘与心得**：计划与实际对比、周期趋势、卡片式学习心得。
- **知识支持**：上传时间管理、LMI 和考试资料；RAG 切块、重叠和检索参数可调，展示原文出处。
- **统一模型服务**：共享 API 配置、系统密钥存储，每次调用记录实际模型、token 与估算费用。

## 项目结构

```text
time-partner-agent/
├── app.py                 # 网页启动入口
├── bootstrap.py           # 安装并启动项目
├── time_partner/          # 应用代码
│   ├── agent/             # 对话理解、上下文与工具执行循环
│   ├── planner/           # 任务排程、日周月视图与提醒
│   ├── journal/           # 心得卡与复盘记录
│   ├── knowledge/         # 文档切块、索引、检索和知识库管理
│   ├── learning/          # 学习数据同步、进度判断与后台跟进
│   ├── ui/                # 计划表主界面、浮窗和后台配置
│   ├── shared/            # 模型接口、数据库、凭据和用量
│   └── paths.py           # 项目资源与本机数据路径
├── prompts/               # 时间管理 Agent 的行为提示词
├── assets/                # 时间表 HTML 与浮窗 JavaScript
├── native/macos/          # 钥匙串与提醒事项的 Swift 桥接
├── scripts/               # 环境设置、私人数据导入导出
├── tests/                 # 隔离数据下的功能与回归检查
└── docs/                  # 课程说明、架构、代码导览、发布记录
```

根目录的 `setup_macos.py`、`data_transfer.py` 保留为兼容命令入口，实现位于 `scripts/`。私人数据仍保存在 `.local/`，不会提交到 GitHub。

## 启动

建议 **Python 3.12**。macOS 首次编译钥匙串桥接需要 Apple Command Line Tools；未安装时先自行运行 `xcode-select --install`。Linux 需要 Python venv 支持；Windows 使用 WSL2 + Ubuntu，暂不支持原生 Windows Python。

```bash
git clone https://github.com/shuaiWL-666/time-partner-agent.git
cd time-partner-agent
python3 bootstrap.py
```

系统 `python3` 较旧时改用 `python3.12`。这是公开仓库，老师无需登录即可查看，也可点击 **Code → Download ZIP** 后解压运行。

启动器在项目内创建 `.venv`、安装依赖，并打开 **http://127.0.0.1:8517/?page=time**。直接打开根地址同样进入计划表。Mac 可双击 `启动 Chatbox.command`；若无执行权限，运行 `chmod +x '启动 Chatbox.command'`。端口被占用时使用 `python3 bootstrap.py --port 8518`。

## 第一次使用

1. 点「模型设置」，填写自己的 API Key，选择账户可用模型。没有 Key 也能查看计划表、心得卡和管理页面。
2. 打开浮动 Agent，讨论目标和当日任务。排程结果以工具回执和实际时间块为准。
3. 拖动时间块调整计划；选中任务后，可让 Agent 针对它讨论或修改。
4. 用「复盘模式」记录实际时间，用「心得卡」记录学到的内容。
5. 到「后台管理 → 资料库」上传自己的资料，查看切块、建立索引，检查回答的来源。

Mac 密钥存入钥匙串。Linux 使用 keyring / Secret Service；没有密钥服务的环境可在启动前设置 `CHATBOX_API_KEY`，自定义接口再设置 `CHATBOX_BASE_URL`。不要把密钥写入源码。ChatGPT 订阅和 API 使用分开；费用显示是估算，实际余额以服务商账单为准。

## 知识库与 RAG

支持包含可提取文字的 PDF、TXT、Markdown；扫描 PDF 需先用外部工具识别为文字。新副本**没有私人教材、LMI 原文或学习历史**，需要自行上传；不以示例文本冒充真实知识库。

语义检索使用本机 Ollama / `bge-m3`：另行安装 Ollama，运行 `ollama pull bge-m3`，保持 `127.0.0.1:11434` 服务运行，再在后台建立向量索引。不安装时可以选择文本检索。

RAG 和排程工具目前是应用内函数接口，**没有独立封装为 MCP 服务**。模型决定何时检索，程序执行参数校验、数据库操作和结果回传。

## 可选的学习跟进与手机提醒

Goomuse：在后台启动学习跟进进程，再连接自己的账号。登录状态仅存在进程内存，重启后重新连接；同步失败不视为已完成练习。

iPhone 提醒需要一台 Mac，并登录 iCloud、启用提醒事项：

```bash
python3 setup_macos.py --reminders
```

然后在应用后台完成系统授权、选择提醒来源并测试通知。已排提醒由系统同步到 iPhone；Mac 休眠或后台停止时，新的练习同步与动态跟进暂停。Linux / WSL 不支持 Apple EventKit。

## 私人数据迁移

GitHub 只同步源码，不同步个人计划、心得、资料或对话。先停止原设备网页和学习跟进后台：

```bash
python3 data_transfer.py export ~/Desktop/time-partner-private.zip --project /原来的/chatbox目录
```

通过私人渠道把备份送到新设备，在**尚未首次启动**的新副本中恢复：

```bash
python3 data_transfer.py restore ~/Downloads/time-partner-private.zip
python3 bootstrap.py
```

备份含个人信息，不要提交仓库。导入修正资料路径，拒绝覆盖已有 `.local`；密钥、网站会话与手机权限需重新配置。旧版数据库作为整体备份，已有历史表会保留，但不再打包音乐生成文件。建议只在一台设备运行自动跟进，避免重复通知。

## 维护

```bash
git pull
python3 bootstrap.py
.venv/bin/python -m unittest discover -s tests -t .
```

默认使用 `requirements.txt` 的兼容范围；`--locked` 可使用本次发布环境的精确依赖版本。依赖升级不重置数据库。实际检查与限制见 [RELEASE.md](docs/RELEASE.md)。

应用默认只监听本机，尚不包含多人登录；不要直接开放到公网。依赖与课堂参考见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
