# QQ Monitor for NTQQ

一个面向 Windows NTQQ 的本地群消息提取与增量推送脚本。

它会读取本机 QQ 数据库，自动解密消息库，按群筛选消息，并把相对上一次推送新增的内容追加发送到你自己的服务器。同时，脚本也会在本地保留一份当天完整消息副本，方便人工核对。

## 特性

- 支持 NTQQ 新版数据库结构
- 自动获取并缓存 QQ 数据库 AES 密钥
- 按群筛选消息，仅推送你关心的群
- 只向服务器追加“新增消息”，不会每次重传全量
- 本地生成每日副本，便于核对当天消息
- 支持 `--local-only`，仅本地提取不上传
- 支持公开模板 + 本地私有配置，适合发布到 GitHub

## 目录说明

```text
qq-monitor/
├── qq_monitor.py
├── config.json
├── config.local.json        # 本地私有配置，不提交
├── group_registry/
│   ├── tracked_groups.json
│   └── tracked_groups.local.json   # 本地私有群配置，不提交
├── push_daily.ps1
├── run_monitor_silent.ps1
└── SETUP.md
```

## 快速开始

### 1. 克隆项目

```powershell
git clone <your-repo-url> C:\qq-monitor
cd C:\qq-monitor
```

### 2. 准备 SQLCipher

把 `sqlcipher-x64.exe` 放到 `tools/` 目录下。

### 3. 配置服务器和本机路径

公开仓库里保留的是 [config.json](config.json) 模板。

实际使用时请复制一份私有配置：

```powershell
Copy-Item .\config.json .\config.local.json
```

然后编辑 `config.local.json`：

- `server_ip`: 你的服务器地址
- `server_user`: 你的服务器用户
- `server_path`: 你的接收目录
- `ssh_key`: 你的 SSH 私钥路径
- `real_nt_db_dir`: 你的本机 NTQQ 数据库目录，可留空走自动发现

### 4. 配置监控群

公开模板是 `group_registry/tracked_groups.json`。

实际使用时请复制私有群配置：

```powershell
Copy-Item .\group_registry\tracked_groups.json .\group_registry\tracked_groups.local.json
```

然后在 `tracked_groups.local.json` 中填写真实群号和群名。

### 5. 首次运行

```powershell
python .\qq_monitor.py
```

仅本地运行：

```powershell
python .\qq_monitor.py --local-only
```

### 6. 日常使用

手动执行 PowerShell 7 脚本：

```powershell
.\push_daily.ps1
```

脚本会输出：

- 今天新增上传了多少条
- 今天读取到的总消息数
- 本地每日副本路径
- 服务器追加目标路径

## 公开仓库与本地私有信息

建议提交到 GitHub 的内容：

- `qq_monitor.py`
- `README.md`
- `SETUP.md`
- `config.json`
- `group_registry/tracked_groups.json`

建议不要提交的内容：

- `config.local.json`
- `group_registry/tracked_groups.local.json`
- `message_exports_json/`
- `push_archives/`
- `logs/`

这些规则已经写进 [.gitignore](.gitignore)。

## 本地副本

每次运行后，脚本会在 `push_archives/` 下生成当天副本：

- `daily_snapshot_YYYYMMDD.json`
- `daily_snapshot_YYYYMMDD.txt`

其中 `.txt` 更适合直接打开查看。

## 上传逻辑

- 服务器端只追加“相对上一次推送新增的消息”
- 本地端额外保存当天完整副本
- 首次运行或状态缺失时，会自动补齐当天消息窗口

## 第三方来源与许可证

本项目中“QQ 数据库密钥获取”相关实现为简化脚本，来源与参考自以下开源项目：

- 上游项目: [QQBackup/qq-win-db-key](https://github.com/QQBackup/qq-win-db-key)
- 参考内容: Windows / NTQQ 密钥提取相关脚本与文档

上游项目在其 `LICENSE` 中声明为“非商用开源协议”（包含署名与非商用等要求）。为保持合规，请在你分发本项目或相关修改版本时至少满足：

- 保留上游作者信息与项目地址
- 明确标注你修改过的内容与日期
- 不得将上游代码或其修改版本用于商业用途
- 同步附带上游许可证文本，或在发布页提供上游 `LICENSE` 的清晰可访问链接

上游许可证与声明请以其仓库原文为准：

- 许可证: [QQBackup/qq-win-db-key/LICENSE](https://github.com/QQBackup/qq-win-db-key/blob/master/LICENSE)
- 仓库首页声明: [QQBackup/qq-win-db-key](https://github.com/QQBackup/qq-win-db-key)

本项目与上游项目仅为“参考与致谢”关系，不代表任何官方隶属、担保或背书。

为便于审计与发布，本项目额外提供：

- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md): 第三方组件、来源、许可证与义务清单
- [COMPLIANCE_CHECKLIST.md](COMPLIANCE_CHECKLIST.md): 发布前开源合规检查项

## 免责声明

请仅在你有权访问和处理相关 QQ 数据的前提下使用本项目，并自行确保符合你所在地区和组织的法律、政策与隐私要求。
