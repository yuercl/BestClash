# BestClash · 公开节点延迟 Top 100

[![更新状态](https://github.com/yuercl/BestClash/actions/workflows/main.yaml/badge.svg)](https://github.com/yuercl/BestClash/actions/workflows/main.yaml)

每天北京时间 02:17，GitHub Actions 在云端自动测速并更新订阅，每次最多发布 100 个三次探测均成功的节点。适用于 Mihomo（Clash Meta）客户端。

## 订阅

把这个地址粘贴到客户端的订阅配置里。

```text
https://raw.githubusercontent.com/yuercl/BestClash/main/proxies.yaml
```

[查看最新延迟榜](ranking.md) · [下载配置](https://raw.githubusercontent.com/yuercl/BestClash/main/proxies.yaml) · [Android 客户端](https://github.com/MetaCubeX/ClashMetaForAndroid/releases)

配置默认选择「自动选择」代理组，客户端可以按你所在网络的延迟重新选择。公开节点由第三方运营，请避免通过它们传输敏感数据。

## 本地订阅服务

在 Linux 或 macOS 上，从仓库目录启动服务。需要 Python 3.10 或更新版本、PyYAML 和 Mihomo。`mihomo` 可以在 `PATH` 中，也可以用 `--mihomo /path/to/mihomo` 指定。

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install PyYAML==6.0.2
./start-local.sh
```

服务在前台运行，按 Ctrl+C 停止。启动时立即在本机测速，每轮成功后间隔 24 小时再更新。首次测速可能需要几分钟，完成后将 `http://127.0.0.1:8787/proxies.yaml` 添加到 Mihomo 客户端。服务会提供最近一次校验成功的本地配置，包含前 100 个以内的可用节点、代理组和分流规则。配置和榜单保存在 `${XDG_STATE_HOME:-$HOME/.local/state}/bestclash`，可用 `--state-dir` 改路径。更新失败后保留上次结果，并在五分钟内重试。

公开订阅来源可以通过正在运行的 HTTP 或混合代理端口下载。下载代理仅用于抓取来源，每个候选节点的延迟仍由本机单独实测。

```bash
./start-local.sh --download-proxy http://127.0.0.1:7890 --port 8787 --interval-hours 24
```

也可以用 `BESTCLASH_DOWNLOAD_PROXY` 环境变量设置下载代理。默认仅监听本机。局域网设备需要订阅时，可传入 `--host 0.0.0.0`，并把订阅 URL 中的 `127.0.0.1` 换成运行服务的电脑的局域网 IP。

也可在另一个终端运行 `./stop-local.sh` 停止服务。如果启动时指定了 `--state-dir`，停止时传入同一个目录。

## 分组与自动分流

导入订阅后使用客户端的「规则」模式。局域网、中国大陆地址、国内媒体和微软服务默认直连。Netflix、国外媒体、Telegram、苹果服务及未命中规则的流量默认走「节点选择」。广告规则默认拦截。可以在客户端为各服务组改选节点或直连。

分流规则和中国大陆 IP 段随订阅内置。规则沿用原仓库的匹配顺序，同一服务的不同域名可命中不同规则。 [原仓库的分流配置](https://github.com/PuddinCat/BestClash/blob/7ae2c3311490c604f7f8cb2119dbe5db5384ec8e/proxies.yaml) · [MetaCubeX 中国大陆 IP 段](https://github.com/MetaCubeX/meta-rules-dat/blob/013293aee016d9d2e9d4999cffbae91445dd38f3/geo/geoip/cn.list)

## 怎么测

1. 逐个下载并解析[公开订阅来源](scripts/sources.txt)，去重后用 Mihomo 校验节点配置。
2. 通过每个候选节点请求 Google 的 HTTPS 204 测试页。首轮延迟最低的最多 300 个节点再测两次，单次超时为 3.5 秒。
3. 三次均返回 HTTP 204 的节点按延迟中位数排序。发布最多 100 个，并在榜单中标注测试时间、环境和结果数量。遇到整批失败时保留上一版。

公开榜单显示 GitHub Actions 经节点访问测试页的往返延迟，本地服务使用运行脚本的电脑重新生成榜单。

## 发布范围

只汇总仓库中列出的公开订阅。节点使用匿名编号，移除来源标签、推广链接和非必要请求头。订阅仍包含客户端连通公开节点所需的地址和认证参数。

基于 [PuddinCat/BestClash](https://github.com/PuddinCat/BestClash)。感谢[所有公开订阅提供者](scripts/sources.txt)。
