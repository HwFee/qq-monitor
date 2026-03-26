# QQ 班级群监控 - Windows 安装指南

## 功能说明

开机自动运行 → QQ 自动登录 → 监听班级群消息 → 自动SCP发给服务器 → 我帮你记住

## 前提条件

- [ ] Windows 11 64位
- [ ] 已安装 QQ 9.x（NTQQ新版）
- [ ] 日常用 SSH 连接过服务器 `49.235.73.79`
- [ ] QQ 设为开机自动启动并保持登录

---

## 第一步：安装 Python

1. 打开 PowerShell（管理员），运行：
```powershell
winget install Python.Python.3.12
```

2. 重启 PowerShell，验证：
```powershell
python --version
```

---

## 第二步：配置 SSH 免密（已有则跳过）

```powershell
# 生成 SSH 密钥（直接回车跳过所有问题）
ssh-keygen -t rsa

# 复制公钥到服务器
type $env:USERPROFILE\.ssh\id_rsa.pub | ssh -o StrictHostKeyChecking=no oath@49.235.73.79 "cat >> ~/.ssh/authorized_keys"
```

---

## 第三步：下载并配置脚本

1. 创建目录 `C:\qq-monitor`
2. 把 `qq_monitor.py` 和 `extract_key.ps1`（见下方）放入此目录
3. 编辑 `qq_monitor.py` 顶部配置区，填写：
   - `QQ_NUM` = 你的QQ号
   - `CLASS_GROUPS` = 班级群号列表

**获取班级群号**：打开 QQ 群 → 群资料 → 群号

---

## 第四步：创建自动登录任务

打开 PowerShell（管理员），运行：

```powershell
$action = New-ScheduledTaskAction -Execute "python" -Argument "C:\qq-monitor\qq_monitor.py" -WorkingDirectory "C:\qq-monitor"
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable

Register-ScheduledTask -TaskName "QQMonitor" -Trigger $trigger -Action $action -Settings $settings -Description "QQ班级群监控"
```

---

## 第一次启动

1. 手动运行一次脚本完成初始化：
```powershell
python C:\qq-monitor\qq_monitor.py
```

2. 首次运行会弹出 QQ 登录窗口 → 手动登录一次 → 之后缓存密钥约12小时有效

---

## 日常使用

- 开机后 QQ 自动登录（设为开机自启）
- 脚本在后台静默运行
- 发现班级群有新消息自动发给我
- 你什么都不用管

---

## 查看运行状态

```powershell
Get-ScheduledTask -TaskName "QQMonitor" | Get-ScheduledTaskInfo
```

## 查看日志

脚本输出重定向到 `C:\Users\<你的用户名>\AppData\Local\Temp\qq_monitor\`

---

## 停止监控

```powershell
Unregister-ScheduledTask -TaskName "QQMonitor" -Confirm:$false
```
