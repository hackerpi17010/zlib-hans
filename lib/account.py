#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Z-Library account management for the zlib-hans launcher.

Only the login token (remix_userid / remix_userkey) is stored, in
state/accounts.json (mode 0600).  Passwords are never written to disk.
Network requests go through urllib and honour the system proxy environment.
"""
from __future__ import annotations

import json
import os
import platform
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / "state"
ACCOUNTS_FILE = STATE_DIR / "accounts.json"
DESKTOP_EXPORT_FILE = STATE_DIR / ".desktop-account.json"
DOMAINS_FILE = ROOT / "config" / "domains.json"
FAST_DOMAINS_FILE = STATE_DIR / "fast-domains.json"
BUILD_STATE_FILE = STATE_DIR / "build.json"

SSL_CONTEXT = ssl.create_default_context()
_STARTED = time.time()
_BASE_DOMAIN = None


class AccountError(Exception):
    """User-facing account error."""


def _now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _app_version():
    try:
        return str(json.loads(BUILD_STATE_FILE.read_text(encoding="utf-8")).get("version") or "3.3.3")
    except Exception:
        return "3.3.3"


def _headers():
    version = _app_version()
    return {
        "User-Agent": f"Z-Library-Desktop/{version}",
        "Accept": "application/json",
        "desktop-app-version": version,
        "desktop-app-os": f"{platform.system()} {platform.release()}",
        "desktop-app-active-time": str(max(0, int(time.time() - _STARTED))),
    }


# --------------------------------------------------------------------------- #
# account storage
# --------------------------------------------------------------------------- #
def _default_state():
    return {"version": 1, "activeId": None, "accounts": []}


def load_accounts():
    if not ACCOUNTS_FILE.exists():
        return _default_state()
    try:
        data = json.loads(ACCOUNTS_FILE.read_text(encoding="utf-8"))
    except Exception as error:
        raise AccountError(f"账号文件无法解析：{error}") from error
    if not isinstance(data, dict):
        raise AccountError("账号文件格式不正确")
    clean = _default_state()
    accounts = data.get("accounts")
    if isinstance(accounts, list):
        for item in accounts:
            if not isinstance(item, dict):
                continue
            account_id = str(item.get("id") or "").strip()
            key = str(item.get("key") or "").strip()
            if not account_id or not key:
                continue
            clean["accounts"].append({
                "id": account_id,
                "key": key,
                "email": str(item.get("email") or ""),
                "name": str(item.get("name") or ""),
                "label": str(item.get("label") or ""),
                "source": str(item.get("source") or "login"),
                "addedAt": str(item.get("addedAt") or _now_iso()),
                "updatedAt": str(item.get("updatedAt") or ""),
                "info": item.get("info") if isinstance(item.get("info"), dict) else {},
            })
    active = data.get("activeId")
    if active is not None:
        active = str(active)
        if any(account["id"] == active for account in clean["accounts"]):
            clean["activeId"] = active
    return clean


def save_accounts(data):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp = ACCOUNTS_FILE.with_name(ACCOUNTS_FILE.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, ACCOUNTS_FILE)
        os.chmod(ACCOUNTS_FILE, 0o600)
    finally:
        if tmp.exists():
            tmp.unlink()


def active_account(data=None):
    data = data or load_accounts()
    active_id = data.get("activeId")
    for account in data["accounts"]:
        if account["id"] == active_id:
            return account
    return None


def upsert_account(account, source="login"):
    data = load_accounts()
    now = _now_iso()
    existing = next((item for item in data["accounts"] if item["id"] == account["id"]), None)
    record = existing if existing is not None else {
        "id": account["id"], "key": account["key"], "email": "", "name": "", "label": "",
        "source": source, "addedAt": now, "updatedAt": "", "info": {},
    }
    record["key"] = account["key"]
    for field in ("email", "name", "label"):
        if field in account and account[field]:
            record[field] = account[field]
    if "info" in account and isinstance(account["info"], dict):
        record["info"] = account["info"]
    record["updatedAt"] = now
    if existing is None:
        data["accounts"].append(record)
    save_accounts(data)
    return record


def set_active(account_id):
    data = load_accounts()
    if account_id is not None and not any(item["id"] == account_id for item in data["accounts"]):
        raise AccountError("账号不存在")
    data["activeId"] = account_id
    save_accounts(data)


def remove_account(account_id):
    data = load_accounts()
    data["accounts"] = [item for item in data["accounts"] if item["id"] != account_id]
    if data.get("activeId") == account_id:
        data["activeId"] = None
    save_accounts(data)


def desktop_export_credentials():
    """Return the credentials the desktop app exported on its last launch."""
    try:
        data = json.loads(DESKTOP_EXPORT_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None
    account_id = str(data.get("id") or "").strip()
    key = str(data.get("key") or "").strip()
    if account_id and key:
        return {"id": account_id, "key": key}
    return None


# --------------------------------------------------------------------------- #
# network
# --------------------------------------------------------------------------- #
def _load_domains():
    domains = []

    def add(item):
        if isinstance(item, str):
            item = item.strip()
            if item and not item.endswith(".onion") and item not in domains:
                domains.append(item)

    try:
        fast = json.loads(FAST_DOMAINS_FILE.read_text(encoding="utf-8"))
        for item in fast.get("domains") or []:
            add(item)
    except Exception:
        pass
    try:
        for item in json.loads(DOMAINS_FILE.read_text(encoding="utf-8")):
            add(item)
    except Exception:
        pass
    return domains


def _request_json(url, data=None, content_type=None, timeout=8.0):
    headers = _headers()
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=SSL_CONTEXT) as response:
            raw = response.read()
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            detail = error.read().decode("utf-8", "replace")[:500]
        except Exception:
            pass
        try:
            payload = json.loads(detail)
        except Exception:
            payload = None
        if isinstance(payload, dict) and payload.get("error"):
            message = str(payload["error"])
            known = {
                "Incorrect email or password": "邮箱或密码不正确",
                "Email not confirmed": "邮箱尚未验证",
                "User not found": "用户不存在",
            }
            raise AccountError(known.get(message, message)) from error
        raise AccountError(f"镜像返回 HTTP {error.code}{('：' + detail) if detail else ''}") from error
    except urllib.error.URLError as error:
        raise AccountError(f"无法连接镜像（{getattr(error, 'reason', error)}）") from error
    except TimeoutError as error:
        raise AccountError("连接镜像超时") from error
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception as error:
        raise AccountError("镜像返回的不是有效 JSON") from error


def _probe(domain):
    try:
        data = _request_json(f"https://{domain}/eapi/info/ok", timeout=3.5)
        return domain if data.get("success") == 1 else None
    except Exception:
        return None


def find_domain(force=False):
    global _BASE_DOMAIN
    if _BASE_DOMAIN and not force:
        return _BASE_DOMAIN
    domains = _load_domains()
    if not domains:
        raise AccountError("没有配置可用的镜像域名")
    executor = ThreadPoolExecutor(max_workers=min(6, len(domains)))
    try:
        futures = [executor.submit(_probe, domain) for domain in domains]
        for future in as_completed(futures):
            domain = future.result()
            if domain:
                _BASE_DOMAIN = domain
                return domain
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
    raise AccountError("所有 Z-Library 镜像均不可用，请检查网络或连接代理")


def _api(path, data=None, content_type=None, timeout=10.0):
    global _BASE_DOMAIN
    last_error = None
    for attempt in range(2):
        try:
            base = find_domain(force=attempt > 0)
            return _request_json(f"https://{base}{path}", data=data, content_type=content_type, timeout=timeout)
        except AccountError as error:
            text = str(error)
            if "无法连接" not in text and "超时" not in text and "均不可用" not in text:
                raise
            last_error = error
            _BASE_DOMAIN = None
    raise last_error


def _multipart(fields):
    boundary = "----zlibhans" + secrets.token_hex(12)
    chunks = []
    for name, value in fields.items():
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
        )
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def login(email, password):
    email = (email or "").strip()
    if not email or not password:
        raise AccountError("请输入邮箱和密码")
    body, content_type = _multipart({"email": email, "password": password})
    payload = _api("/eapi/user/login", data=body, content_type=content_type)
    if payload.get("success") != 1:
        raise AccountError(str(payload.get("error") or "登录失败，请检查邮箱和密码"))
    user = payload.get("user") or {}
    account_id = str(user.get("id") or "").strip()
    key = str(user.get("remix_userkey") or "").strip()
    if not account_id or not key:
        raise AccountError("登录响应缺少账号凭据")
    return {"id": account_id, "key": key, "email": email}


def validate(account):
    path = "/eapi/user/check-auth-credentials/{}/{}".format(
        urllib.parse.quote(account["id"], safe=""), urllib.parse.quote(account["key"], safe="")
    )
    payload = _api(path)
    if payload.get("success") == 0:
        raise AccountError(str(payload.get("error") or "账号校验失败"))
    return bool(payload.get("valid"))


def fetch_info(account):
    path = "/eapi/desktop-app/popup/{}/{}".format(
        urllib.parse.quote(account["id"], safe=""), urllib.parse.quote(account["key"], safe="")
    )
    payload = _api(path)
    if payload.get("success") != 1:
        raise AccountError(str(payload.get("error") or "无法获取账号信息"))
    result = payload.get("result") or {}
    labels = result.get("labels") if isinstance(result.get("labels"), dict) else {}
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    links = result.get("links") if isinstance(result.get("links"), dict) else {}

    def number(name):
        try:
            return int(data.get(name) or 0)
        except (TypeError, ValueError):
            return 0

    info = {
        "premium": bool(result.get("premium")),
        "user_name": str(data.get("user-name") or ""),
        "downloads_daily": number("downloads-daily"),
        "downloads_limit": number("downloads-limit"),
        "donations": data.get("donations", 0),
        "premium_expiration": str(labels.get("premium-expiration-date") or ""),
        "labels": {str(k): str(v) for k, v in labels.items()},
        "links": {str(k): str(v) for k, v in links.items()},
        "fetchedAt": _now_iso(),
        "base": f"https://{_BASE_DOMAIN}" if _BASE_DOMAIN else "",
    }
    return info


def refresh_account(account, update=True):
    """Fetch account info and persist it (without exposing the token)."""
    info = fetch_info(account)
    if update:
        upsert_account({"id": account["id"], "key": account["key"], "email": account.get("email", ""),
                        "info": info}, source=account.get("source", "login"))
    return info
