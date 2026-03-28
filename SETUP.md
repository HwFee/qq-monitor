# Setup Guide

## 环境要求

- Windows 11
- NTQQ
- Python 3.12+
- SSH 可连接到你自己的服务器
- SQLCipher CLI

## 安装 Python

```powershell
winget install Python.Python.3.12
python --version
```

## 准备 SSH

请确保以下命令能连通你自己的服务器：

```powershell
ssh your-user@your-server
```

如需生成密钥：

```powershell
ssh-keygen -t rsa
```

## 配置项目

### 1. 私有运行配置

```powershell
Copy-Item .\config.json .\config.local.json
```

填写：

- `server_ip`
- `server_user`
- `server_path`
- `ssh_key`
- `real_nt_db_dir`

### 2. 私有群配置

```powershell
Copy-Item .\group_registry\tracked_groups.json .\group_registry\tracked_groups.local.json
```

### 3. SQLCipher

把 `sqlcipher-x64.exe` 放到 `tools\` 下。

## 手动运行

```powershell
python .\qq_monitor.py
```

## PowerShell 7 日常脚本

```powershell
.\push_daily.ps1
```

这个脚本会自动切到 PowerShell 7，并在控制台显示：

- 是否执行成功
- 新增上传消息数
- 当天读取消息总数
- 本地副本路径

## 静默运行

```powershell
.\run_monitor_silent.ps1
```

日志会输出到 `logs\` 目录。

## 计划任务

可以把 `run_monitor_silent.ps1` 注册为登录后自动执行的任务。

示例：

```powershell
$pwsh = "C:\Program Files\PowerShell\7\pwsh.exe"
$script = "C:\qq-monitor\run_monitor_silent.ps1"
$action = New-ScheduledTaskAction -Execute $pwsh -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -AtLogOn
Register-ScheduledTask -TaskName "QQMonitor" -Trigger $trigger -Action $action
```
