# 时间伙伴 · Time Partner Agent

一个以时间表为主界面的个人学习与时间管理 Agent：在浮动对话中讨论目标、计划、执行和复盘，把确认的安排真实保存到 SQLite。包含日/周/月时间表、拖动调整、实际用时对比和心得卡墙。

本仓库包含完整应用源码、前端资源、Agent 提示词、数据库建表代码、RAG 切块与检索、Goomuse 接口、Mac 提醒事项桥接、音乐 MCP 示例及 GLM-OCR 下载/接入脚本。**个人数据库、对话、上传的教材、API Key、网站密码、模型权重和虚拟环境不放入 GitHub。** 没有附带虚构的学习历史。

课程提交与老师复跑说明见 [docs/ASSIGNMENT.md](docs/ASSIGNMENT.md)。

## 在另一台设备启动

建议 Python 3.12、Git；提醒功能建议 macOS 14 或更新版本。macOS 首次编译钥匙串桥接需要 Apple Command Line Tools（如未安装，先自行运行 `xcode-select --install`）。Linux 需要 Python venv 支持；Windows 使用 WSL2 + Ubuntu，暂不支持原生 Windows Python。

```bash
git clone https://github.com/shuaiWL-666/time-partner-agent.git
cd time-partner-agent
python3 bootstrap.py
```

如果系统的 `python3` 版本较旧，改用 `python3.12` 执行上述命令。

这是私有仓库：新设备需要用有仓库权限的 GitHub 账号登录 Git/GitHub Desktop，也可以在 GitHub 页面 Download ZIP 后解压启动。

启动器会在本项目内创建 `.venv`、安装依赖；在 Mac 上编译钥匙串桥接，然后打开：

**http://127.0.0.1:8517/?page=time**

Mac 也可以双击 `启动 Chatbox.command`。遇到执行权限问题，先在终端运行 `chmod +x '启动 Chatbox.command'`。首次安装需要联网；关闭启动终端会停止网页。端口被占用时：`python3 bootstrap.py --port 8518`。

## 第一次使用

1. 点「模型设置」，填写自己的模型服务 API Key，选择账号实际能调用的模型；支持自定义模型 ID。所有聊天和 Agent 共用这里的配置，不会因接口失败偷偷切换成本地模型。
2. 在浮窗里讨论目标和当天任务，确认的安排写进计划表。拖动色块调整时间，选中时间块会把对应任务带入 Agent。
3. 切换「复盘模式」记录实际投入，切换「心得卡」记下学习与思考。
4. 在后台资料库上传自己的 LMI/时间管理/考试/学习资料。源文件、切块和索引保存在本机。新克隆不包含原设备的私人知识库，未上传资料时不能声称已参考你的教材。

每次模型调用会显示实际模型、token 和费用估算；费用规则是代码中记录的参考版本，不等于服务商账单或账户剩余额度。

Mac 密钥存入系统钥匙串。Linux 桌面使用 keyring/Secret Service；无系统密钥服务的 WSL/服务器可在启动前设置 `CHATBOX_API_KEY`，自定义接口再设置 `CHATBOX_BASE_URL`，密钥只用于匹配的接口。不要把真实密钥写进源码或提交到 Git。ChatGPT 订阅和这里的 API 调用分开。

## RAG 与数据

- `time_store.py`：真实 SQLite 数据库，启动时自动建表。
- `time_rag.py`：字符切块、重叠、段落边界、切块预览、索引版本；后台可调参数。
- `time_knowledge.py`：按分类检索与原文片段接口。
- `time_agent.py`：检索/统计等工具；本地语义向量使用 Ollama 的 `bge-m3`。
- `time_conversation.py` + `time_partner_prompt.md`：模型工具循环和行为规则。

语义检索需另外安装 Ollama，并运行 `ollama pull bge-m3`，保持本机 `127.0.0.1:11434` 服务运行，再在后台建立向量索引。不安装时可以在后台改为文本检索。检索设置不会把资料自动变成可靠建议，回答仍需要核对来源。RAG 目前是应用内部函数接口，尚未封装为独立 MCP 服务；音乐工具使用 MCP。

## 把原设备的数据搬过来

GitHub 同步源码，**不会自动同步两台设备的计划、心得或对话**。不要把正在使用的 SQLite 放在 Git 中来回合并。

先停止原设备的网页以及「学习跟进」后台。在下载的新仓库中执行下列命令；`--project` 指向原来运行 Chatbox 的目录：

```bash
python3 data_transfer.py export ~/Desktop/time-partner-private.zip --project /原来的/chatbox目录
```

通过 AirDrop、加密移动盘等私人渠道把 ZIP 送到新设备。在**尚未首次启动**的新仓库里运行：

```bash
python3 data_transfer.py restore ~/Downloads/time-partner-private.zip
python3 bootstrap.py
```

备份包含个人数据与上传文件，不能上传仓库或发给不相关的人。导入会修正知识库原文件的绝对路径；目标已有 `.local` 时会拒绝覆盖。系统钥匙串、Goomuse 登录会话与手机提醒权限需要在新设备重新配置。迁移后建议只让一台设备承担自动学习跟进和提醒，避免重复推送。若需要多设备实时共用，下一步应部署一个有登录验证的服务端；本版本不是云同步产品。

## 可选模块

### iPhone 提醒（需一台 Mac）

```bash
python3 setup_macos.py --reminders
```

Mac 登录 iCloud 并启用提醒事项；在应用后台进行系统授权，选择提醒来源并发测试通知。EventKit 可以把已排提醒同步给 iPhone；Mac 休眠或关闭学习跟进后台时，新练习同步与动态追踪暂停。Linux/WSL 能使用聊天和计划表，但不能使用 Apple EventKit。原设备收到过通知，不代表新设备已完成授权。

### Goomuse 学习跟进

后台页启动独立跟进进程，再在连接窗口登录自己的账号。登录状态只在进程内存中，重启后需要重新连接。网站接口变化或账号状态可能导致同步失败；不会把没有同步到的数据当作已完成记录。

### Hugging Face GLM-OCR

```bash
python3 setup_ocr.py
```

这会创建独立 `.venv-ocr` 并下载固定版本模型，体积较大，需要足够磁盘/内存。已有权重可在 OCR 环境下运行 `download_ocr_model.py --weights /路径/model.safetensors`，脚本会校验并补齐配置文件。模型权重不在 GitHub 中。文档识别入口：`?page=ocr`。

### 音乐 MCP 示例

入口 `?page=music`，包含真实 MIDI 生成与 WAV 合成。Python MCP 服务与 MIT 许可证位于 `vendor/daw-midi-generator-mcp/`，使用项目环境的 Python 启动。模型共创需要 API 配置；不包含专业音色库或 CLAP 模型。课堂参考出处见 [vendor/SOURCES.md](vendor/SOURCES.md)。

## 维护

```bash
git pull
python3 bootstrap.py
```

默认按 `requirements.txt` 安装；`requirements.lock.txt` 与 OCR lock 文件是原开发机的版本记录，精确复现可用 `python3 bootstrap.py --locked`，不同平台可能需要改用兼容范围。安装依赖不会迁移或重置个人库。

运行基础检查：`.venv/bin/python -m unittest test_core test_music test_time_rag`。测试使用隔离数据，不代表已验证真实模型、手机通知或其他操作系统。发布前检查和已知限制见 [docs/RELEASE.md](docs/RELEASE.md)。

架构图：[任务执行循环](docs/01-agent-task-loop.svg) · [当前系统结构](docs/02-current-chatbox-system.svg)。图为已有实现的说明快照，以实际代码为准。

应用默认只监听本机，不含多人身份认证。不要直接开放到公网。第三方源码保留原始来源与许可证；本仓库未额外授予第三方代码超出其原许可证的使用权。
