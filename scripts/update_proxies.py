import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener, urlopen

import yaml

from benchmark import TEST_URL, TOP_COUNT, rank_proxies


ROOT = Path(__file__).resolve().parents[1]
MAX_DOWNLOAD = 10 * 1024 * 1024
SELECT_GROUP = "节点选择"
AUTO_GROUP = "自动选择"
DIRECT_GROUP = "🎯 全球直连"
REJECT_GROUP = "🛑 全球拦截"
PUBLIC_TYPES = {"ss", "ssr", "socks5", "http", "vmess", "vless", "trojan", "hysteria", "hysteria2", "anytls"}
NODE_FIELDS = {
    "type", "server", "port", "cipher", "alterId", "obfs", "obfs-param",
    "protocol", "protocol-param", "up", "down", "tls",
    "skip-cert-verify", "servername", "sni", "alpn", "client-fingerprint", "fingerprint",
    "network", "flow", "encryption", "packet-encoding", "udp", "tfo",
}
CREDENTIAL_FIELDS = {
    "ss": {"password"},
    "ssr": {"password"},
    "vmess": {"uuid"},
    "vless": {"uuid"},
    "trojan": {"password"},
    "hysteria": {"auth", "auth-str"},
    "hysteria2": {"password", "obfs-password"},
    "anytls": {"password"},
}
TRANSPORT_FIELDS = {
    "ws-opts": {"path", "max-early-data", "early-data-header-name"},
    "http-opts": {"method", "path"},
    "h2-opts": {"host", "path"},
    "grpc-opts": {"grpc-service-name"},
    "xhttp-opts": {"host", "path", "mode"},
    "reality-opts": {"public-key", "short-id"},
}


class SubscriptionLoader(yaml.SafeLoader):
    def construct_document(self, node):
        # PyYAML otherwise keeps only the last occurrence of a repeated key.
        # A repeated top-level key is a common result of concatenating feeds.
        if isinstance(node, yaml.MappingNode):
            keys = [key.value for key, _ in node.value if isinstance(key, yaml.ScalarNode)]
            if len(set(keys)) != len(keys):
                raise yaml.YAMLError("duplicate top-level key")
        return super().construct_document(node)


def download_proxy_url(value):
    if not value:
        return ""
    try:
        url = urlsplit(value)
        if (
            url.scheme == "http"
            and url.hostname
            and url.port != 0
            and url.path in ("", "/")
            and not (url.query or url.fragment)
        ):
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("use an HTTP/mixed proxy URL such as http://127.0.0.1:7890")


def fetch_proxies(url, download_proxy=""):
    try:
        request = Request(url, headers={"User-Agent": "clash.meta"})
        open_url = urlopen
        if download_proxy:
            open_url = build_opener(ProxyHandler({"http": download_proxy, "https": download_proxy})).open
        with open_url(request, timeout=20) as response:
            body = response.read(MAX_DOWNLOAD + 1)
        if len(body) > MAX_DOWNLOAD:
            return [], "response exceeds 10 MiB"
        config = yaml.load(body, Loader=SubscriptionLoader)
    except HTTPError as error:
        return [], f"HTTP {error.code}"
    except (OSError, HTTPException, ValueError, RecursionError, yaml.YAMLError) as error:
        return [], type(error).__name__

    proxies = config.get("proxies") if isinstance(config, dict) else None
    if not isinstance(proxies, list) or not proxies:
        return [], "no proxies list"
    return proxies, None


def sanitize_proxy(node):
    if not isinstance(node, dict):
        return None
    kind = node.get("type")
    server = node.get("server")
    if not isinstance(kind, str) or kind not in PUBLIC_TYPES:
        return None
    if not isinstance(server, str) or not server.strip():
        return None
    if node.get("username") or node.get("plugin") or node.get("dialer-proxy"):
        return None
    fields = NODE_FIELDS | CREDENTIAL_FIELDS.get(kind, set())
    clean = {key: value for key, value in node.items() if key in fields}
    if kind == "hysteria" and clean.get("auth"):
        clean.pop("auth-str", None)
    for section, fields in TRANSPORT_FIELDS.items():
        options = node.get(section)
        if not isinstance(options, dict):
            continue
        clean[section] = {key: value for key, value in options.items() if key in fields}
        headers = options.get("headers")
        if section in {"ws-opts", "http-opts"} and isinstance(headers, dict):
            host = next((value for key, value in headers.items()
                         if isinstance(key, str) and key.lower() == "host"), None)
            if host:
                clean[section]["headers"] = {"Host": host}
    return clean


def canonical_proxy(node):
    return yaml.safe_dump(node, allow_unicode=True, sort_keys=True)


def named_proxy(node, canonical):
    identifier = hashlib.sha256(canonical.encode()).hexdigest()[:12]
    return {"name": f"{node['type'].upper()}-{identifier}", **node}


def collect_proxies(urls, download_proxy=""):
    proxies = []
    used = set()
    fetch = partial(fetch_proxies, download_proxy=download_proxy)
    with ThreadPoolExecutor(max_workers=8) as executor:
        for index, (nodes, error) in enumerate(executor.map(fetch, urls), 1):
            if error:
                print(f"Source {index}: skipped ({error})")
                continue
            before = len(proxies)
            for raw in nodes:
                node = sanitize_proxy(raw)
                if not node:
                    continue
                key = canonical_proxy(node)
                if key in used:
                    continue
                used.add(key)
                proxies.append(named_proxy(node, key))
            print(f"Source {index}: kept {len(proxies) - before} of {len(nodes)} nodes")
    return proxies


def build_config(proxies):
    names = [proxy["name"] for proxy in proxies]
    service_choices = [SELECT_GROUP, AUTO_GROUP, DIRECT_GROUP, *names]
    service_groups = {
        "🎥 NETFLIX": service_choices,
        "⛔️ 广告拦截": [REJECT_GROUP, DIRECT_GROUP, SELECT_GROUP],
        "🌍 国外媒体": service_choices,
        "🌏 国内媒体": [DIRECT_GROUP, SELECT_GROUP],
        "Ⓜ️ 微软服务": [DIRECT_GROUP, SELECT_GROUP, AUTO_GROUP, *names],
        "📲 电报信息": service_choices,
        "🍎 苹果服务": service_choices,
        DIRECT_GROUP: ["DIRECT"],
        REJECT_GROUP: ["REJECT", "DIRECT"],
        "🐟 漏网之鱼": service_choices,
    }
    rules = (ROOT / "scripts" / "routing_rules.txt").read_text(encoding="utf-8").splitlines()
    china_cidrs = (ROOT / "scripts" / "china_cidrs.txt").read_text(encoding="utf-8").splitlines()
    return {
        "port": 7890,
        "socks-port": 7891,
        "mode": "rule",
        "proxies": proxies,
        "proxy-groups": [
            {"name": SELECT_GROUP, "type": "select", "proxies": [AUTO_GROUP, *names, "DIRECT"]},
            {
                "name": AUTO_GROUP,
                "type": "url-test",
                "url": TEST_URL,
                "expected-status": 204,
                "interval": 300,
                "lazy": True,
                "proxies": names,
            },
            *[
                {"name": name, "type": "select", "proxies": list(choices)}
                for name, choices in service_groups.items()
            ],
        ],
        "rule-providers": {
            "china-ip": {
                "type": "inline",
                "behavior": "ipcidr",
                "payload": [cidr for cidr in china_cidrs if cidr and not cidr.startswith("#")],
            },
        },
        "rules": [rule for rule in rules if rule and not rule.startswith("#")],
    }


def validate(config, candidate, mihomo):
    candidate.write_text(
        yaml.safe_dump(config, allow_unicode=True, sort_keys=False, width=120),
        encoding="utf-8",
    )
    return subprocess.run(
        [mihomo, "-t", "-d", str(candidate.parent), "-f", str(candidate)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=30,
        check=False,
    ).returncode == 0


def compatible_proxies(proxies, candidate, mihomo):
    if validate({"proxies": proxies}, candidate, mihomo):
        return proxies
    if len(proxies) == 1:
        return []
    # Narrow a bad batch to the entries Mihomo rejects.
    middle = len(proxies) // 2
    return compatible_proxies(proxies[:middle], candidate, mihomo) + compatible_proxies(
        proxies[middle:], candidate, mihomo
    )


def write_ranking(path, ranked, checked, reachable, location):
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# 节点延迟榜",
        "",
        f"测速时间 **{timestamp}** · 测速环境 **{location}**",
        "",
        f"测速 **{checked}** 个节点，首轮成功 **{reachable}** 个，发布 **{len(ranked)}** 个。",
        "",
        "首轮按延迟筛选最多 300 个节点复测。三次均返回 HTTP 204 的节点按往返延迟中位数排序。",
        "",
        "| 名次 | 节点 | 延迟中位数 |",
        "| ---: | --- | ---: |",
    ]
    lines.extend(f"| {index} | {node['name']} | {delay} ms |" for index, (node, delay) in enumerate(ranked, 1))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mihomo", default="mihomo")
    parser.add_argument("--output", type=Path, default=ROOT / "proxies.yaml")
    parser.add_argument("--ranking", type=Path, default=ROOT / "ranking.md")
    parser.add_argument(
        "--download-proxy", type=download_proxy_url, default=os.environ.get("BESTCLASH_DOWNLOAD_PROXY", "")
    )
    args = parser.parse_args()

    output = args.output.resolve()
    lines = (ROOT / "scripts" / "sources.txt").read_text(encoding="utf-8").splitlines()
    urls = [line for line in lines if line and not line.startswith("#")]
    proxies = collect_proxies(urls, args.download_proxy)
    if not proxies:
        sys.exit("No usable subscription nodes. Existing configuration retained.")

    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        workdir = Path(directory)
        candidate = workdir / "proxies.yaml"
        try:
            verified = compatible_proxies(proxies, candidate, args.mihomo)
            ranked, checked, reachable = rank_proxies(verified, workdir, args.mihomo)
            if not ranked:
                sys.exit("No node passed the latency tests. Existing subscription retained.")
            if not validate(build_config([node for node, _ in ranked]), candidate, args.mihomo):
                sys.exit("Mihomo rejected the resulting configuration. Existing subscription retained.")
        except (OSError, subprocess.TimeoutExpired) as error:
            sys.exit(f"Could not run Mihomo validation ({type(error).__name__}). Existing configuration retained.")
        ranking = workdir / "ranking.md"
        location = "GitHub Actions 云端" if os.environ.get("GITHUB_ACTIONS") == "true" else "本地运行环境"
        write_ranking(ranking, ranked, checked, reachable, location)
        os.replace(candidate, output)
        os.replace(ranking, args.ranking)
    print(f"Published {len(ranked)} of up to {TOP_COUNT} nodes.")


if __name__ == "__main__":
    main()
