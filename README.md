# QQ 班级群监控

自动监控 QQ 班级群消息，解密本地数据库后推送到服务器。

## 功能

- 开机自启，QQ 自动登录后静默后台运行
- 自动获取 NTQQ 数据库密钥
- 监控指定班级群的新消息（课程表/考试/通知等）
- 发现新消息自动推送到服务器
- 密钥缓存约12小时有效

## 适用版本

- Windows 11 64位
- QQ 9.x (NTQQ)

## 使用前提

- [ ] Python 3.12+
- [ ] QQ 已登录并设为开机自启
- [ ] SSH 密钥已配置，可免密登录服务器

## 快速开始

### 1. 克隆仓库

```powershell
git clone https://github.com/HwFee/qq-monitor.git C:\qq-monitor
```

### 2. 配置

编辑 `qq_monitor.py` 顶部配置区：

```python
QQ_NUM = "你的QQ号"
CLASS_GROUPS = ["班级群号1", "班级群号2"]
SERVER_IP = "服务器IP"
```

### 3. 安装依赖

```powershell
pip install requests
```

### 4. 配置开机任务

```powershell
$action = New-ScheduledTaskAction -Execute "python" -Argument "C:\qq-monitor\qq_monitor.py"
$trigger = New-ScheduledTaskTrigger -AtLogOn
Register-ScheduledTask -TaskName "QQMonitor" -Trigger $trigger -Action $action
```

### 5. 首次运行

手动运行一次，弹出 QQ 登录窗口后手动登录一次，密钥会自动缓存。

```powershell
python C:\qq-monitor\qq_monitor.py
```

## 获取班级群号

打开 QQ 群 → 群资料 → 群号

## 停止监控

```powershell
Unregister-ScheduledTask -TaskName "QQMonitor" -Confirm:$false
```

## 目录结构

```
qq-monitor/
├── README.md
├── qq_monitor.py       # 主脚本
└── SETUP.md            # 详细安装指南
```

## 安全说明

- 脚本只读取本地 QQ 数据库，不会上传任何账号密码
- SSH 密钥建议设置密码保护
- 密钥缓存有效期约12小时，过期后需重新登录 QQ
