# WorkBuddy 每日自动联网抓取与更新指南

本源码包已参照 **Thysrael/Horizon** 架构完成改造，内置零依赖 Python 3 采集器与本地自动加载机制。

## 一、目录说明
- `index.html`：主工作台（打开时会自动读取 `data/latest_news.js`，无需手动导入，双击即可看到当天最新新闻）
- `standalone_all_in_one.html`：单文件离线版（适合发手机或上传免费静态托管）
- `config.horizon.json`：Horizon 风格采集配置（内置国内直连权威 RSS 源 + 可选 Google News 源、四大板块均衡配额、同题去重阈值）
- `scripts/fetch_news.py`：核心采集脚本，执行后会同时生成：
  - `data/latest_news.json`（标准 Horizon JSON）
  - `data/latest_news.js`（供 `index.html` 免服务器自动加载）
  - `data/latest_digest.md`（带首发日期与原文直达链接的核验简报）
- `run_daily.sh`：一键执行脚本

## 二、发给 WorkBuddy 的直接指令（复制即用）
把本压缩包解压后交给 WorkBuddy，直接发送下面这段话：

> 请帮我在这个项目目录里配置一个每天早上 07:30 自动执行的定时任务：
> 1. 运行 `python3 scripts/fetch_news.py --config config.horizon.json --hours 24 --output data/latest_news.json`（要求先立刻试跑一次验证网络通畅，检查生成的 `data/latest_news.json`、`data/latest_news.js` 和 `data/latest_digest.md`）。
> 2. 每天抓取完成后，自动核对 `data/latest_digest.md` 里的每条新闻是否保留了原始发布日期和权威来源链接，不要把抓取时间写成首发日期，也不要把非官方传闻写成已官宣。
> 3. 完成后向我汇报今天实际抓取到的有效条数，提醒我直接打开 `index.html` 一键生成抖音 9:16 图文。

## 三、手动测试命令
在项目根目录执行：
```bash
python3 scripts/fetch_news.py --config config.horizon.json --hours 24
```
运行成功后，直接双击打开 `index.html`，页面会自动把日期切到今天并加载刚抓回来的最新热点。
