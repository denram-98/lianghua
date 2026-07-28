# Windows 任务计划

该目录负责把日常仿真运维注册为 5 个 Windows 工作日任务。研究流水线不会自动注册，应按需要手动运行。

## 前置条件

1. 在项目根目录创建 `.venv` 或 `.venv1` 并安装 `requirements.txt`；注册脚本优先使用这两个环境，否则使用 PATH 中的 `python`。
2. 将 `TUSHARE_TOKEN` 设置为用户或系统环境变量；任务计划不会自动加载根目录 `.env`。
3. 按需设置 `ALERT_WEBHOOK_URL` 和钉钉加签用的 `DINGTALK_SECRET`。
4. 先在相同 Python 环境中手动运行 `python start.py --run morning`，确认配置和缓存可用。

## 注册

在项目根目录的 PowerShell 中运行：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\ops\register_windows_tasks.ps1
```

脚本使用项目根目录作为 Working Directory，并创建：

| 任务名 | 时间 | 命令 | 说明 |
|---|---|---|---|
| `QuantFetch` | 07:30 | `scripts/fetch_market_data.py` | 更新日常日线缓存 |
| `QuantMorning` | 08:30 | `scripts/run_morning.py` | 生成目标权重，不成交 |
| `QuantMonitor` | 09:25 | `scripts/monitor.py --loop` | 循环监控至配置的收盘时间 |
| `QuantOpenExecute` | 09:31 | `scripts/run_open_execute.py` | 执行开盘仿真调仓 |
| `QuantEod` | 16:05 | `scripts/eod_review.py` | 盘后复盘 |

注册使用 `-Force`，重复执行会更新同名任务。

## 注册后验证

任务计划只能验证工作日触发规则，不能代替交易日历判断；各脚本会根据 `final work/config/ops.yaml` 的 `schedule.skip_non_trading_days` 自行决定是否跳过。

建议逐个手动触发：

```powershell
schtasks /Run /TN QuantFetch
schtasks /Run /TN QuantMorning
schtasks /Run /TN QuantOpenExecute
schtasks /Run /TN QuantMonitor
schtasks /Run /TN QuantEod
```

随后检查：

```powershell
Get-Content "final work\reports\ops\last_run.json"
Get-Content "logs\trading\$(Get-Date -Format yyyy-MM-dd).log"
```

重点确认：

- 任务 Action 指向预期的虚拟环境 Python。
- `QuantMonitor` 的脚本路径和 `--loop` 是分开的参数。
- `QuantMorning` 只生成当日 `target_weights.csv`。
- `QuantOpenExecute` 在目标权重成功后更新 `portfolio_state.json`。
- 任务账户可以访问网络、项目目录和所需环境变量。

## 停止循环监控

```powershell
python start.py --run monitor_stop
# 或
python scripts/monitor.py --stop
```

该命令写入 `ops.yaml` 配置的 STOP 文件，循环监控检测后退出。

## 卸载

```powershell
Unregister-ScheduledTask -TaskName QuantFetch -Confirm:$false
Unregister-ScheduledTask -TaskName QuantMorning -Confirm:$false
Unregister-ScheduledTask -TaskName QuantMonitor -Confirm:$false
Unregister-ScheduledTask -TaskName QuantOpenExecute -Confirm:$false
Unregister-ScheduledTask -TaskName QuantEod -Confirm:$false
```
