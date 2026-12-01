import argparse
import fcntl
import logging
import math
import os
import shutil
import signal
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep

from update_proxies import download_proxy_url


DEFAULT_STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "bestclash"
UPDATE_TIMEOUT = 20 * 60
RETRY_DELAY = 5 * 60


class SubscriptionHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.respond(send_body=True)

    def do_HEAD(self):
        self.respond(send_body=False)

    def respond(self, send_body):
        if self.path.split("?", 1)[0] != "/proxies.yaml":
            self.send_response(404)
            content_type = "text/plain; charset=utf-8"
            body = b"Not found\n"
        else:
            try:
                body = self.server.subscription.read_bytes()
            except FileNotFoundError:
                self.send_response(503)
                self.send_header("Retry-After", "60")
                content_type = "text/plain; charset=utf-8"
                body = b"Local subscription is not ready yet. Retry after the first successful update.\n"
            except OSError:
                self.send_response(500)
                content_type = "text/plain; charset=utf-8"
                body = b"Could not read the local subscription.\n"
            else:
                self.send_response(200)
                content_type = "application/yaml; charset=utf-8"
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if send_body:
            self.wfile.write(body)

    def log_message(self, *_):
        pass


def generate_update(workdir, mihomo, download_proxy, stopping):
    env = os.environ.copy()
    env.pop("GITHUB_ACTIONS", None)
    env["BESTCLASH_DOWNLOAD_PROXY"] = download_proxy
    command = [
        sys.executable, "-B", "-u", str(Path(__file__).with_name("update_proxies.py")),
        "--mihomo", mihomo,
        "--output", str(workdir / "proxies.yaml"),
        "--ranking", str(workdir / "ranking.md"),
    ]
    deadline = monotonic() + UPDATE_TIMEOUT
    with subprocess.Popen(command, env=env, start_new_session=True) as process:
        while not stopping.is_set() and monotonic() < deadline:
            code = process.poll()
            if code is not None:
                return code == 0
            stopping.wait(0.5)

        if not stopping.is_set():
            logging.error("Update exceeded %d minutes", UPDATE_TIMEOUT // 60)
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        except ProcessLookupError:
            pass
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    return False


def update_loop(state_dir, mihomo, download_proxy, interval, stopping):
    while not stopping.is_set():
        logging.info("Starting the local subscription update")
        try:
            with TemporaryDirectory(prefix="update-", dir=state_dir) as directory:
                workdir = Path(directory)
                success = generate_update(workdir, mihomo, download_proxy, stopping)
                if success:
                    os.replace(workdir / "ranking.md", state_dir / "ranking.md")
                    os.replace(workdir / "proxies.yaml", state_dir / "proxies.yaml")
        except OSError as error:
            logging.error("Could not generate or publish the local subscription: %s", error)
            success = False
        if stopping.is_set():
            return
        delay = interval if success else min(interval, RETRY_DELAY)
        if success:
            logging.info("Local subscription updated")
        else:
            logging.warning("Update failed. Retrying in %g seconds", delay)
        stopping.wait(delay)


def stop_local(state_dir):
    try:
        lock = (state_dir / ".lock").open("r")
    except FileNotFoundError:
        return
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            pass
        try:
            pid = int(lock.read())
        except ValueError:
            raise OSError("The active instance has no PID recorded. Stop it from its terminal or service manager.")
        if pid <= 1:
            raise OSError("Invalid PID in the active BestClash lock file.")
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        deadline = monotonic() + 10
        while monotonic() < deadline:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                sleep(0.1)
        raise OSError("Timed out waiting for BestClash to stop.")


def main():
    parser = argparse.ArgumentParser(description="Serve a periodically updated local BestClash subscription")
    parser.add_argument("--host", default="127.0.0.1", help="listen address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8787, help="HTTP port (default: 8787)")
    parser.add_argument("--interval-hours", type=float, default=24, help="hours between updates (default: 24)")
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE, help="directory for local results")
    parser.add_argument("--stop", action="store_true", help="stop the instance using this state directory")
    parser.add_argument("--mihomo", default="mihomo", help="Mihomo executable name or path")
    parser.add_argument(
        "--download-proxy", type=download_proxy_url, default=os.environ.get("BESTCLASH_DOWNLOAD_PROXY", ""),
        help="HTTP/mixed proxy used to download public subscriptions",
    )
    args = parser.parse_args()
    state_dir = args.state_dir.expanduser().resolve()
    if args.stop:
        try:
            stop_local(state_dir)
        except OSError as error:
            parser.exit(1, f"{error}\n")
        print("BestClash local service is stopped.")
        return
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    interval = args.interval_hours * 3600
    if not math.isfinite(interval) or interval < 1:
        parser.error("--interval-hours must represent at least one second")
    mihomo = shutil.which(args.mihomo)
    if not mihomo:
        parser.error("Mihomo not found. Install it or pass --mihomo /path/to/mihomo")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    stopping = Event()
    with (state_dir / ".lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(1, "Another BestClash instance is using this state directory.\n")
        signal.signal(signal.SIGTERM, lambda *_: stopping.set())
        lock.seek(0)
        lock.truncate()
        lock.write(f"{os.getpid()}\n")
        lock.flush()
        try:
            server = ThreadingHTTPServer((args.host, args.port), SubscriptionHandler)
        except OSError as error:
            parser.exit(1, f"Could not listen on {args.host}:{args.port}: {error}\n")
        with server:
            server.subscription = state_dir / "proxies.yaml"
            updater = Thread(target=update_loop, args=(state_dir, mihomo, args.download_proxy, interval, stopping))
            updater.start()
            logging.info("Subscription URL: http://%s:%d/proxies.yaml", args.host, args.port)
            try:
                server.timeout = 0.5
                while not stopping.is_set():
                    server.handle_request()
            except KeyboardInterrupt:
                pass
            finally:
                stopping.set()
                updater.join()


if __name__ == "__main__":
    main()
