# Windows 任务计划

## 前置

1. 在项目根目录安装依赖：`pip install -r requirements.txt`
2. 设置环境变量 `TUSHARE_TOKEN`（拉取行情需要）
3. 可选：`ALERT_WEBHOOK_URL`（盘中告警）

## 注册任务

```powershell
cd E:\aaalianghua
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\ops\register_windows_tasks.ps1
```

将创建 5 个工作日任务：

| 任务名 | 时间 | 脚本 |
|--------|------|------|
| QuantFetch | 07:30 | `scripts/fetch_market_data.py` |
| QuantMorning | 08:30 | `scripts/run_morning.py` |
| QuantOpenExecute | 09:31 | `scripts/run_open_execute.py` |
| QuantMonitor | 09:25 | `scripts/monitor.py --loop` |
| QuantEod | 16:05 | `scripts/eod_review.py` |

## 手动测试

```powershell
schtasks /Run /TN QuantMorning
type logs\trading\2026-06-01.log
type "final work\reports\ops\last_run.json"
```

## 卸载

```powershell
Unregister-ScheduledTask -TaskName QuantFetch -Confirm:$false
Unregister-ScheduledTask -TaskName QuantMorning -Confirm:$false
Unregister-ScheduledTask -TaskName QuantOpenExecute -Confirm:$false
Unregister-ScheduledTask -TaskName QuantMonitor -Confirm:$false
Unregister-ScheduledTask -TaskName QuantEod -Confirm:$false
```
