# 抖闻工坊（Horizon 实时采集增强版）— WorkBuddy 源码包

本源码包参照 [Thysrael/Horizon](https://github.com/Thysrael/Horizon) 架构升级，开箱即可在 WorkBuddy 中实现「每天定时自动联网抓取 → 原始发布时间过滤 → 同题去重与板块配额 → 自动载入网页工作台出图」。

## 文件清单
- `index.html`：WorkBuddy 主工作台（启动时自动读取 `data/latest_news.js`，无需手动导入）
- `standalone_all_in_one.html`：单文件离线版（内置全部配图，适合手机或免费静态托管）
- `config.horizon.json`：Horizon 采集配置（含国内直连权威 RSS 源 + 可选 Google News 源、四大板块均衡配额与评分门槛）
- `scripts/fetch_news.py`：零依赖 Python 3 实时采集脚本（输出 `data/latest_news.json`、`data/latest_news.js`、`data/latest_digest.md`）
- `run_daily.sh`：一键运行脚本
- `WORKBUDDY_SETUP.md`：WorkBuddy 定时任务配置步骤与直接可用的复制指令
- `editorial_photos/`：6 张编辑级配图素材

## 快速启动
```bash
python3 scripts/fetch_news.py --config config.horizon.json --hours 24
```
执行完成后，直接打开 `index.html` 即可看到当天自动更新的实时热点。详细定时配置见 `WORKBUDDY_SETUP.md`。
