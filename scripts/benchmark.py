import http.client
import ipaddress
import json
import socket
import statistics
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, urlencode

import yaml


TEST_URL = "https://www.gstatic.com/generate_204"
TIMEOUT_MS = 3500
TOP_COUNT = 100
RETEST_COUNT = 300
WORKERS = 48


class Controller(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.path = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def request(path, endpoint, timeout=5):
    connection = Controller(path, timeout)
    try:
        connection.request("GET", endpoint)
        response = connection.getresponse()
        return json.load(response) if response.status == 200 else {}
    finally:
        connection.close()


@lru_cache(maxsize=None)
def public_address(host):
    try:
        addresses = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return None
    for _, _, _, _, address in addresses:
        ip = ipaddress.ip_address(address[0])
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if ip.is_global and not ip.is_multicast:
            return str(ip)
    return None


def benchmark_proxy(proxy):
    host = proxy["server"]
    address = public_address(host)
    if not address:
        return None
    copy = {**proxy, "server": address}
    if host != address:
        if proxy["type"] in {"vmess", "vless"}:
            copy.setdefault("servername", host)
        elif proxy["type"] in {"trojan", "hysteria", "hysteria2", "anytls", "socks5", "http"}:
            copy.setdefault("sni", host)
    return copy


def wait_for_controller(process, path):
    for _ in range(100):
        if process.poll() is not None:
            break
        if path.exists():
            try:
                if request(path, "/version", timeout=1).get("version"):
                    return
            except OSError:
                pass
        time.sleep(0.05)
    raise OSError("Mihomo controller failed to start")


def measure(path, proxy):
    query = urlencode({"url": TEST_URL, "timeout": TIMEOUT_MS, "expected": 204})
    name = quote(proxy["name"], safe="")
    try:
        delay = request(path, f"/proxies/{name}/delay?{query}").get("delay")
        if not isinstance(delay, int) or not 0 < delay <= TIMEOUT_MS:
            return None
        # The delay endpoint can return a time for an unexpected HTTP status.
        # Mihomo records whether the expected status matched in the URL history.
        state = request(path, f"/proxies/{name}").get("extra", {}).get(TEST_URL, {})
        return delay if state.get("alive") else None
    except (OSError, http.client.HTTPException, ValueError):
        return None


def rank_proxies(proxies, workdir, mihomo):
    with (
        TemporaryDirectory(prefix="bestclash-", dir="/tmp") as socket_dir,
        ThreadPoolExecutor(max_workers=WORKERS) as executor,
    ):
        test_proxies = [p for p in executor.map(benchmark_proxy, proxies) if p]
        if not test_proxies:
            return [], 0, 0
        print(f"Testing {len(test_proxies)} nodes with publicly routable addresses", flush=True)
        path = Path(socket_dir) / "controller.sock"
        config = workdir / "benchmark.yaml"
        config.write_text(yaml.safe_dump({
            "external-controller-unix": str(path),
            "log-level": "silent",
            "proxies": test_proxies,
        }, allow_unicode=True), encoding="utf-8")
        with subprocess.Popen(
            [mihomo, "-d", str(workdir), "-f", str(config)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as process:
            try:
                wait_for_controller(process, path)

                def test(proxy):
                    return measure(path, proxy)

                preliminary = [
                    (delay, proxy["name"], proxy)
                    for proxy, delay in zip(test_proxies, executor.map(test, test_proxies))
                    if delay is not None
                ]
                finalists = sorted(preliminary)[:RETEST_COUNT]
                print(f"First pass: {len(preliminary)} successful. Retesting {len(finalists)}.", flush=True)
                candidates = [proxy for _, _, proxy in finalists]
                second = list(executor.map(test, candidates))
                third = list(executor.map(test, candidates))
                ranked = sorted(
                    (int(statistics.median([first, again, last])), name)
                    for (first, name, _), again, last in zip(finalists, second, third)
                    if again is not None and last is not None
                )
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
    selected = {proxy["name"]: proxy for proxy in proxies}
    return [(selected[name], delay) for delay, name in ranked[:TOP_COUNT]], len(test_proxies), len(preliminary)
