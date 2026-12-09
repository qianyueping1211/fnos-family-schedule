"""
fnOS In-App One-Click Updater for 排课 (family-schedule).
Architecture: fnOS App Center Unix Socket preferred (9.3 10900-safe), hot-replace fallback (9.8).
Zero external dependencies (Python 3 stdlib only).
"""

import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import tarfile
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.request import ProxyHandler, Request, build_opener, urlopen


GITHUB_REPO = "qianyueping1211/fnos-family-schedule"
APP_NAME = "family-schedule"
APPCENTER_SOCKET = "/var/run/com.trim.app.center.sock"
ERR_CODE_10900 = 10900
MAX_SUBMIT_10900_RETRIES = 3
COMMON_LOCAL_PROXY_PORTS = (7890, 7897, 7893, 10809, 10808, 20171, 20172, 1080, 8080)


def _probe_tcp_port(host: str, port: int, timeout: float = 0.15) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((host, port)) == 0
    except OSError:
        return False
    finally:
        s.close()


def resolve_proxy(configured_proxy: str = "", probe_local: bool = True) -> str:
    """Resolve proxy in priority order: user config > env vars > auto-detected local NAS proxy."""
    cfg = (configured_proxy or "").strip()
    if cfg:
        if "://" not in cfg:
            cfg = f"http://{cfg}"
        return cfg

    for env_key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        val = (os.environ.get(env_key) or "").strip()
        if val:
            return val

    if probe_local:
        for port in COMMON_LOCAL_PROXY_PORTS:
            if _probe_tcp_port("127.0.0.1", port):
                return f"http://127.0.0.1:{port}"
    return ""


class AppCenterError(Exception):
    def __init__(self, message: str, code: Optional[int] = None, retryable: bool = True):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def tag_to_manifest_version(tag: str) -> Optional[str]:
    """Convert v0.1.0-custom.8 -> 0.1.8, or v0.1.8 -> 0.1.8."""
    t = tag.strip().lstrip("v")
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)-custom\.(\d+)$", t)
    if m:
        major, minor, patch, rev = map(int, m.groups())
        return f"{major}.{minor}.{patch * 1000 + rev}"
    m2 = re.match(r"^(\d+)\.(\d+)\.(\d+)$", t)
    if m2:
        return t
    return None


def parse_version_tuple(ver: str) -> Tuple[int, ...]:
    parts = re.findall(r"\d+", str(ver or "0"))
    return tuple(int(p) for p in parts) if parts else (0,)


def is_newer_version(latest: str, current: str) -> bool:
    return parse_version_tuple(latest) > parse_version_tuple(current)


def get_installed_version(app_dir: Optional[str] = None) -> str:
    base = app_dir or os.path.dirname(os.path.abspath(__file__))
    ver_file = os.path.join(base, "version.txt")
    if os.path.isfile(ver_file):
        try:
            with open(ver_file, "r", encoding="utf-8") as vf:
                v = vf.read().strip()
            if v:
                return v
        except OSError:
            pass
    # Fallback: fnOS manifest in parent dir
    for candidate in (
        os.path.join(os.path.dirname(base), "manifest"),
        f"/var/apps/{APP_NAME}/INFO",
    ):
        if os.path.isfile(candidate):
            try:
                with open(candidate, "r", encoding="utf-8", errors="ignore") as cf:
                    text = cf.read()
                m = re.search(r"^version\s*=\s*(\S+)", text, re.M)
                if m:
                    return m.group(1).strip()
            except OSError:
                pass
    return "0.1.0"


def verify_fpk_archive(fpk_path: str, expected_sha256: str, expected_version: str) -> None:
    """Verify SHA-256, appname, manifest version, and app.tgz md5 checksum."""
    h = hashlib.sha256()
    with open(fpk_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    actual_sha = h.hexdigest().lower()
    if expected_sha256 and actual_sha != expected_sha256.lower():
        raise AppCenterError(f"安装包 SHA-256 校验失败（期望 {expected_sha256[:12]}，实际 {actual_sha[:12]}）")

    with tarfile.open(fpk_path, "r:*") as tf:
        manifest_member = tf.extractfile("manifest")
        if manifest_member is None:
            raise AppCenterError("安装包缺少 manifest 文件")
        manifest_text = manifest_member.read().decode("utf-8", errors="replace")

        m_app = re.search(r"^appname\s*=\s*(\S+)", manifest_text, re.M)
        if not m_app or m_app.group(1).strip() != APP_NAME:
            raise AppCenterError("安装包 appname 与当前应用不匹配")

        m_ver = re.search(r"^version\s*=\s*(\S+)", manifest_text, re.M)
        if not m_ver or m_ver.group(1).strip() != expected_version:
            raise AppCenterError(
                f"安装包版本号不匹配（manifest={m_ver.group(1) if m_ver else '无'}，期望={expected_version}）"
            )

        app_tgz = tf.extractfile("app.tgz")
        if app_tgz is None:
            raise AppCenterError("安装包缺少 app.tgz")
        payload = app_tgz.read()
        m_ck = re.search(r"^checksum\s*=\s*(\S+)", manifest_text, re.M)
        if m_ck:
            actual_md5 = hashlib.md5(payload).hexdigest().lower()
            if actual_md5 != m_ck.group(1).strip().lower():
                raise AppCenterError("安装包 app.tgz MD5 校验失败")


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: int = 30):
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


class AppCenterClient:
    """fnOS App Center Unix Socket RPC client implementing 9.3 10900 rules."""

    def __init__(
        self,
        socket_path: str = APPCENTER_SOCKET,
        rpc_caller: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None,
    ):
        self.socket_path = socket_path
        self._rpc_caller = rpc_caller

    def is_available(self) -> bool:
        if self._rpc_caller is not None:
            return True
        return hasattr(socket, "AF_UNIX") and os.path.exists(self.socket_path)

    def call(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self._rpc_caller is not None:
            return self._rpc_caller(path, payload)
        conn = UnixHTTPConnection(self.socket_path, timeout=30)
        try:
            body = json.dumps(payload).encode("utf-8")
            conn.request("POST", path, body=body, headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw) if raw.strip() else {}
            if resp.status >= 400 and "code" not in data:
                raise AppCenterError(f"应用中心接口返回 HTTP {resp.status}")
            return data
        finally:
            conn.close()

    def _extract_code(self, resp: Dict[str, Any]) -> int:
        if "code" in resp and resp["code"] is not None:
            try:
                return int(resp["code"])
            except (TypeError, ValueError):
                return 0
        if "errno" in resp and resp["errno"] is not None:
            try:
                return int(resp["errno"])
            except (TypeError, ValueError):
                return 0
        return 0

    def _prepare_update_payload(self, base_payload: Dict[str, Any], volume_id: int) -> Dict[str, Any]:
        """Always re-read /rpc/v1/update/info right before submitting update/task (Rule 9.3 #1-#3)."""
        info_resp = self.call("/rpc/v1/update/info", base_payload)
        details = info_resp.get("data") if isinstance(info_resp.get("data"), dict) else info_resp
        system_params: Dict[str, Any] = {
            "agreedToProtocol": True,
            "installVolumeID": volume_id,
            "dataVolumeId": volume_id,
            "immediateStart": True,
        }
        pv = details.get("packageVerification") or {}
        pv_status = pv.get("status")
        if pv_status and pv_status != "verified":
            fingerprint = pv.get("fingerprint")
            if not fingerprint:
                raise AppCenterError("飞牛未返回安装包确认信息，请在应用中心手动安装")
            system_params["signatureConfirmation"] = fingerprint

        submit_payload = dict(base_payload)
        submit_payload["systemParameters"] = system_params
        submit_payload["customParameters"] = []
        return submit_payload

    def submit_update_with_retry(self, base_payload: Dict[str, Any], volume_id: int = 1) -> str:
        """Submit /rpc/v1/update/task; retry up to 3 times on 10900 with fresh update/info."""
        last_code = 0
        for attempt in range(MAX_SUBMIT_10900_RETRIES):
            submit_payload = self._prepare_update_payload(base_payload, volume_id)
            resp = self.call("/rpc/v1/update/task", submit_payload)
            code = self._extract_code(resp)
            if code == 0:
                data = resp.get("data") if isinstance(resp.get("data"), dict) else resp
                task_id = str(data.get("taskId") or data.get("task_id") or data.get("id") or "")
                return task_id
            last_code = code
            if code == ERR_CODE_10900:
                continue
            raise AppCenterError(f"应用中心拒绝升级请求（错误码 {code}）", code=code)

        if last_code == ERR_CODE_10900:
            raise AppCenterError(
                "安装包校验已过期，飞牛要求重新确认；请稍后重试，或在应用中心手动安装一次",
                code=ERR_CODE_10900,
            )
        raise AppCenterError("应用中心升级提交失败", code=last_code)

    def submit_and_poll(
        self,
        base_payload: Dict[str, Any],
        volume_id: int = 1,
        max_polls: int = 30,
        poll_interval: float = 2.0,
    ) -> Dict[str, Any]:
        """Submit update task and poll /rpc/v1/common/status; on poll 10900 resubmit once."""
        task_id = self.submit_update_with_retry(base_payload, volume_id=volume_id)
        poll_10900_retried = False

        for _ in range(max_polls):
            resp = self.call("/rpc/v1/common/status", {"taskId": task_id})
            code = self._extract_code(resp)
            if code == ERR_CODE_10900:
                if not poll_10900_retried:
                    poll_10900_retried = True
                    task_id = self.submit_update_with_retry(base_payload, volume_id=volume_id)
                    continue
                raise AppCenterError(
                    "安装包校验已过期，飞牛要求重新确认；请稍后重试，或在应用中心手动安装一次",
                    code=ERR_CODE_10900,
                )
            if code != 0:
                raise AppCenterError(f"应用中心升级执行失败（错误码 {code}）", code=code)

            data = resp.get("data") if isinstance(resp.get("data"), dict) else resp
            st = str(data.get("status") or data.get("state") or "").lower()
            if st in ("success", "succeeded", "done", "completed", "finished"):
                return {"status": "completed", "taskId": task_id}
            if st in ("failed", "error", "cancelled"):
                err_code = self._extract_code(data)
                if err_code == ERR_CODE_10900:
                    if not poll_10900_retried:
                        poll_10900_retried = True
                        task_id = self.submit_update_with_retry(base_payload, volume_id=volume_id)
                        continue
                    raise AppCenterError(
                        "安装包校验已过期，飞牛要求重新确认；请稍后重试，或在应用中心手动安装一次",
                        code=ERR_CODE_10900,
                    )
                raise AppCenterError(data.get("message") or "应用中心升级任务失败", code=err_code)

            if poll_interval > 0:
                time.sleep(poll_interval)

        return {"status": "submitted", "taskId": task_id}


class UpdateManager:
    def __init__(self, app_dir: Optional[str] = None, var_dir: Optional[str] = None, boot_version: Optional[str] = None):
        self.app_dir = app_dir or os.path.dirname(os.path.abspath(__file__))
        self.var_dir = var_dir or os.environ.get("TRIM_PKGVAR", self.app_dir)
        self.boot_version = boot_version or get_installed_version(self.app_dir)
        self._lock = threading.Lock()
        self._state: Dict[str, Any] = {
            "status": "idle",  # idle | running | restarting | completed | failed
            "stage": "",
            "message": "",
            "target_version": "",
            "method": "",
            "updated_at": 0,
        }

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            st = dict(self._state)
        st["current_version"] = self.boot_version
        return st

    def _set_state(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)
            self._state["updated_at"] = int(time.time())

    def _http_get_bytes(self, url: str, proxy: str = "", headers: Optional[Dict[str, str]] = None, timeout: int = 30) -> bytes:
        hdrs = {"User-Agent": "fnos-family-schedule-updater"}
        if headers:
            hdrs.update(headers)
        curl_bin = shutil.which("curl")
        if curl_bin and proxy:
            cmd = [curl_bin, "-fsSL", "--connect-timeout", "15", "--max-time", str(timeout), "--proxy", proxy]
            for k, v in hdrs.items():
                cmd.extend(["-H", f"{k}: {v}"])
            cmd.append(url)
            proc = subprocess.run(cmd, capture_output=True)
            if proc.returncode == 0:
                return proc.stdout
            raise AppCenterError(f"通过代理 {proxy} 请求失败: {proc.stderr.decode('utf-8', 'replace').strip()[:160]}")

        req = Request(url, headers=hdrs)
        if proxy and not proxy.startswith("socks"):
            opener = build_opener(ProxyHandler({"http": proxy, "https": proxy}))
            with opener.open(req, timeout=timeout) as resp:
                return resp.read()
        with urlopen(req, timeout=timeout) as resp:
            return resp.read()

    def _parse_releases_atom(self, xml_bytes: bytes, include_prerelease: bool) -> List[Dict[str, Any]]:
        """Fallback parser for github.com/<repo>/releases.atom (immune to api.github.com 403 rate limits)."""
        root = ET.fromstring(xml_bytes)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        candidates: List[Dict[str, Any]] = []
        for entry in root.findall("atom:entry", ns):
            link_el = entry.find("atom:link", ns)
            href = (link_el.attrib.get("href") or "") if link_el is not None else ""
            m_tag = re.search(r"/releases/tag/([^/?#]+)$", href)
            if not m_tag:
                continue
            tag = m_tag.group(1)
            title_el = entry.find("atom:title", ns)
            title = (title_el.text or tag) if title_el is not None else tag
            is_pre = ("测试版" in title) or ("-custom." in tag and not include_prerelease)
            if ("测试版" in title) and not include_prerelease:
                continue
            manifest_ver = tag_to_manifest_version(tag)
            if not manifest_ver:
                continue
            updated_el = entry.find("atom:updated", ns)
            published_at = (updated_el.text or "") if updated_el is not None else ""
            base_dl = f"https://github.com/{GITHUB_REPO}/releases/download/{tag}"
            candidates.append(
                {
                    "tag": tag,
                    "version": manifest_ver,
                    "prerelease": "测试版" in title,
                    "name": title,
                    "notes": "",
                    "published_at": published_at,
                    "html_url": href,
                    "fpk_url": f"{base_dl}/{APP_NAME}.fpk",
                    "fpk_name": f"{APP_NAME}.fpk",
                    "fpk_size": 0,
                    "sha256_url": f"{base_dl}/{APP_NAME}.fpk.sha256",
                }
            )
        return candidates

    def check_update(self, include_prerelease: bool = True, proxy: str = "") -> Dict[str, Any]:
        current = self.boot_version
        effective_proxy = resolve_proxy(proxy)
        candidates: List[Dict[str, Any]] = []

        # Primary: GitHub Releases API; automatic fallback to releases.atom on 403 rate limit
        api_url = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=15"
        try:
            raw = self._http_get_bytes(
                api_url,
                proxy=effective_proxy,
                headers={"Accept": "application/vnd.github+json"},
                timeout=25,
            )
            releases = json.loads(raw.decode("utf-8"))
            for rel in releases:
                if rel.get("draft"):
                    continue
                if rel.get("prerelease") and not include_prerelease:
                    continue
                tag = rel.get("tag_name", "")
                manifest_ver = tag_to_manifest_version(tag)
                if not manifest_ver:
                    continue
                assets = rel.get("assets") or []
                fpk_asset = next((a for a in assets if str(a.get("name", "")).endswith(".fpk")), None)
                sha_asset = next((a for a in assets if str(a.get("name", "")).endswith(".fpk.sha256")), None)
                if not fpk_asset:
                    continue
                candidates.append(
                    {
                        "tag": tag,
                        "version": manifest_ver,
                        "prerelease": bool(rel.get("prerelease")),
                        "name": rel.get("name") or tag,
                        "notes": rel.get("body") or "",
                        "published_at": rel.get("published_at") or "",
                        "html_url": rel.get("html_url") or "",
                        "fpk_url": fpk_asset.get("browser_download_url", ""),
                        "fpk_name": fpk_asset.get("name", ""),
                        "fpk_size": fpk_asset.get("size", 0),
                        "sha256_url": sha_asset.get("browser_download_url", "") if sha_asset else "",
                    }
                )
        except Exception:
            atom_url = f"https://github.com/{GITHUB_REPO}/releases.atom"
            atom_raw = self._http_get_bytes(atom_url, proxy=effective_proxy, timeout=25)
            candidates = self._parse_releases_atom(atom_raw, include_prerelease=include_prerelease)

        if not candidates:
            return {
                "current_version": current,
                "has_update": False,
                "latest": None,
                "proxy_used": effective_proxy,
            }

        candidates.sort(key=lambda x: parse_version_tuple(x["version"]), reverse=True)
        latest = candidates[0]
        return {
            "current_version": current,
            "has_update": is_newer_version(latest["version"], current),
            "latest": latest,
            "proxy_used": effective_proxy,
        }

    def start_update(self, include_prerelease: bool = True, proxy: str = "") -> Dict[str, Any]:
        with self._lock:
            if self._state["status"] == "running":
                return dict(self._state)
            self._state = {
                "status": "running",
                "stage": "checking",
                "message": "正在获取最新版本信息...",
                "target_version": "",
                "method": "",
                "updated_at": int(time.time()),
            }

        t = threading.Thread(target=self._run_update_worker, args=(include_prerelease, proxy), daemon=True)
        t.start()
        return self.get_status()

    def _download_file(self, url: str, dest: str, proxy: str = "") -> None:
        curl_bin = shutil.which("curl")
        if curl_bin and proxy:
            cmd = [
                curl_bin, "-fsSL", "--retry", "2", "--connect-timeout", "15", "--max-time", "120",
                "--proxy", proxy, "-H", "User-Agent: fnos-family-schedule-updater", "-o", dest, url,
            ]
            proc = subprocess.run(cmd, capture_output=True)
            if proc.returncode == 0:
                return
            raise AppCenterError(f"通过代理 {proxy} 下载失败: {proc.stderr.decode('utf-8', 'replace').strip()[:160]}")

        req = Request(url, headers={"User-Agent": "fnos-family-schedule-updater"})
        if proxy and not proxy.startswith("socks"):
            opener = build_opener(ProxyHandler({"http": proxy, "https": proxy}))
            with opener.open(req, timeout=90) as resp, open(dest, "wb") as f:
                shutil.copyfileobj(resp, f)
            return
        with urlopen(req, timeout=90) as resp, open(dest, "wb") as f:
            shutil.copyfileobj(resp, f)

    def _hot_replace_from_fpk(self, fpk_path: str, target_version: str) -> None:
        """Fallback hot-replace: backup DB, extract app.tgz, update app files, restart service."""
        db_file = os.path.join(self.var_dir, "schedule.db")
        if os.path.isfile(db_file):
            shutil.copy2(db_file, os.path.join(self.var_dir, "schedule.db.pre-upgrade.bak"))

        app_dest = os.environ.get("TRIM_APPDEST") or os.path.dirname(self.app_dir)
        tmp_dir = tempfile.mkdtemp(prefix="fs-hotreplace-")
        try:
            with tarfile.open(fpk_path, "r:*") as tf:
                tf.extract("app.tgz", tmp_dir)
            app_tgz_path = os.path.join(tmp_dir, "app.tgz")
            extract_dir = os.path.join(tmp_dir, "extracted")
            os.makedirs(extract_dir, exist_ok=True)
            with tarfile.open(app_tgz_path, "r:*") as atf:
                atf.extractall(extract_dir)

            # Copy updated server and ui directories into TRIM_APPDEST
            for sub in ("server", "ui"):
                src_sub = os.path.join(extract_dir, sub)
                dst_sub = os.path.join(app_dest, sub)
                if os.path.isdir(src_sub):
                    shutil.copytree(src_sub, dst_sub, dirs_exist_ok=True)

            # Stamp version.txt
            with open(os.path.join(app_dest, "server", "version.txt"), "w", encoding="utf-8") as vf:
                vf.write(target_version + "\n")

            # Also update cmd/* permissions if present
            cmd_dir = os.path.join(os.path.dirname(app_dest), "cmd")
            if os.path.isdir(cmd_dir):
                for name in os.listdir(cmd_dir):
                    p = os.path.join(cmd_dir, name)
                    if os.path.isfile(p):
                        os.chmod(p, 0o755)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        self._set_state(
            status="restarting",
            stage="restarting",
            method="hot_replace",
            message=f"已更新到 v{target_version}，正在重启服务...",
        )

        main_cmd = ""
        for cand in (
            os.path.join(os.path.dirname(app_dest), "cmd", "main"),
            f"/var/apps/{APP_NAME}/cmd/main",
        ):
            if os.path.isfile(cand):
                main_cmd = cand
                break
        if main_cmd:
            env = dict(os.environ)
            env["TRIM_APPDEST"] = app_dest
            env["TRIM_PKGVAR"] = self.var_dir
            subprocess.Popen(
                ["/bin/bash", "-c", f"sleep 1 && /bin/bash '{main_cmd}' restart"],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

    def _run_update_worker(self, include_prerelease: bool, proxy: str = "") -> None:
        try:
            effective_proxy = resolve_proxy(proxy)
            info = self.check_update(include_prerelease=include_prerelease, proxy=effective_proxy)
            latest = info.get("latest")
            if not latest or not info.get("has_update"):
                self._set_state(status="completed", stage="done", message="当前已是最新版本")
                return

            target_ver = latest["version"]
            proxy_hint = f"（代理 {effective_proxy}）" if effective_proxy else ""
            self._set_state(
                stage="downloading",
                target_version=target_ver,
                message=f"正在下载 v{target_ver} ({latest['tag']}){proxy_hint}...",
            )

            upd_dir = os.path.join(self.var_dir, "updates")
            os.makedirs(upd_dir, exist_ok=True)
            fpk_path = os.path.join(upd_dir, f"{APP_NAME}-{target_ver}.fpk")
            self._download_file(latest["fpk_url"], fpk_path, proxy=effective_proxy)

            expected_sha = ""
            if latest.get("sha256_url"):
                sha_path = fpk_path + ".sha256"
                self._download_file(latest["sha256_url"], sha_path, proxy=effective_proxy)
                with open(sha_path, "r", encoding="utf-8") as sf:
                    expected_sha = sf.read().strip().split()[0]

            self._set_state(stage="verifying", message="正在校验安装包 SHA-256 与完整性...")
            verify_fpk_archive(fpk_path, expected_sha, target_ver)

            # Prefer fnOS App Center upgrade channel; fallback to hot-replace if unavailable
            client = AppCenterClient()
            if client.is_available():
                try:
                    self._set_state(
                        stage="appcenter",
                        method="appcenter",
                        message="正在提交至飞牛应用中心升级...",
                    )
                    dl_resp = client.call("/rpc/v1/download/task", {"filePath": fpk_path, "appName": APP_NAME})
                    if client._extract_code(dl_resp) == 0:
                        dl_data = dl_resp.get("data") if isinstance(dl_resp.get("data"), dict) else dl_resp
                        dl_task_id = str(dl_data.get("taskId") or dl_data.get("id") or "")
                        base_payload = {"appName": APP_NAME, "filePath": fpk_path}
                        if dl_task_id:
                            base_payload["taskId"] = dl_task_id
                        client.submit_and_poll(base_payload, volume_id=1)
                        self._set_state(
                            status="restarting",
                            stage="restarting",
                            method="appcenter",
                            message=f"飞牛应用中心正在完成 v{target_ver} 升级，请稍候自动刷新...",
                        )
                        return
                except AppCenterError as ace:
                    if ace.code == ERR_CODE_10900:
                        self._set_state(status="failed", stage="failed", message=str(ace))
                        return
                    # Other App Center API incompatibilities fall back cleanly to hot-replace
                except Exception:
                    pass

            self._set_state(
                stage="hot_replace",
                method="hot_replace",
                message="正在执行本地热更新并备份数据...",
            )
            self._hot_replace_from_fpk(fpk_path, target_ver)
        except Exception as exc:
            self._set_state(status="failed", stage="failed", message=f"更新失败：{exc}")
