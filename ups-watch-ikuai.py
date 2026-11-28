#!/usr/bin/env python3
# ups-watch-ikuai.py — iKuai API 查询助手（B方案：问爱快 WAN2 状态）
# 只做只读查询，不改爱快任何配置。
# 用法：
#   ups-watch-ikuai.py check   -> stdout 只输出一个词：up / down / unknown（供 ups-watch.sh 捕获）
#   ups-watch-ikuai.py probe   -> 登录并打印 lan ether_info / wan 的原始 JSON（首次部署时人工确认字段）
# 检测字段（实测 2026-11-29）：homepage TYPE=wan_stat 在爱快 3.7.19 上报 30006 不可用；
# 改用 lan ether_info，按 interface（wan2）找 eth2，读 link（1=通，0=断）。
# wan show 的 pppoe_status/internet 在本机上恒为 0/3、无 IP，不可作判断依据。
# 密码从 /opt/ups-watch/config 读（IKUAI_PASS），不经过命令行/环境变量，不进日志。
# 登录：POST /Action/login，passwd=MD5(明文)小写hex，pass=Base64("salt_11"+明文)；
# 成功 Result=10000 并返回 Set-Cookie，存到 /var/lib/ups-watch/ikuai_cookie（600），后续调用带上；
# 调用返回 Result=10014 表示会话过期，自动重新登录再试一次。
import sys
import os
import json
import hashlib
import base64
import urllib.request
import urllib.error

CONFIG = "/opt/ups-watch/config"
COOKIE_FILE = "/var/lib/ups-watch/ikuai_cookie"
TIMEOUT = 5


def load_config():
    cfg = {}
    try:
        with open(CONFIG, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip()
                    # 支持行内注释：带引号的值只取引号内的部分（# 在引号内也保留）；
                    # 无引号的值去掉 # 后的注释，再去首尾引号。
                    if v.startswith('"'):
                        end = v.find('"', 1)
                        if end != -1:
                            v = v[1:end]
                        else:
                            v = v[1:]
                    else:
                        v = v.split("#", 1)[0].strip()
                        if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
                            v = v[1:-1]
                    cfg[k] = v
    except OSError as e:
        print(f"读配置失败: {e}", file=sys.stderr)
    return cfg


def md5hex(s):
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def b64salt(pw):
    return base64.b64encode(("salt_11" + pw).encode("utf-8")).decode("ascii")


def http_post(url, payload, cookie=None):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json;charset=UTF-8")
    req.add_header("Referer", url.rsplit("/Action/", 1)[0] + "/")
    if cookie:
        req.add_header("Cookie", cookie)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            body = resp.read().decode("utf-8", "replace")
            set_cookie = resp.headers.get("Set-Cookie")
            return body, set_cookie
    except urllib.error.HTTPError as e:
        return e.read().decode("utf-8", "replace"), None
    except Exception:
        raise


def load_cookie():
    try:
        with open(COOKIE_FILE, "r", encoding="utf-8") as f:
            c = f.read().strip()
            return c or None
    except OSError:
        return None


def save_cookie(cookie):
    try:
        os.makedirs(os.path.dirname(COOKIE_FILE), exist_ok=True)
        with open(COOKIE_FILE, "w", encoding="utf-8") as f:
            f.write(cookie)
        os.chmod(COOKIE_FILE, 0o600)
    except OSError as e:
        print(f"保存 cookie 失败: {e}", file=sys.stderr)


def login(cfg):
    base = cfg.get("IKUAI_URL", "http://192.168.1.11").rstrip("/")
    user = cfg.get("IKUAI_USER", "admin")
    pw = cfg.get("IKUAI_PASS", "")
    if not pw:
        print("IKUAI_PASS 为空", file=sys.stderr)
        return None
    payload = {
        "username": user,
        "passwd": md5hex(pw),
        "pass": b64salt(pw),
        "remember_password": "",
    }
    try:
        body, set_cookie = http_post(base + "/Action/login", payload)
    except Exception as e:
        print(f"登录请求失败: {e}", file=sys.stderr)
        return None
    try:
        r = json.loads(body)
    except ValueError:
        print(f"登录返回非 JSON: {body[:200]}", file=sys.stderr)
        return None
    if r.get("Result") != 10000:
        print(f"登录失败 Result={r.get('Result')} ErrMsg={r.get('ErrMsg')}", file=sys.stderr)
        return None
    if not set_cookie:
        print("登录成功但未返回 Set-Cookie", file=sys.stderr)
        return None
    cookie = set_cookie.split(";", 1)[0].strip()
    save_cookie(cookie)
    return cookie


def call(cfg, func_name, param, cookie):
    base = cfg.get("IKUAI_URL", "http://192.168.1.11").rstrip("/")
    payload = {"func_name": func_name, "action": "show", "param": param}
    try:
        body, _ = http_post(base + "/Action/call", payload, cookie=cookie)
    except Exception as e:
        print(f"调用 {func_name} 失败: {e}", file=sys.stderr)
        return None
    try:
        return json.loads(body)
    except ValueError:
        print(f"{func_name} 返回非 JSON: {body[:200]}", file=sys.stderr)
        return None


def ensure_login(cfg):
    cookie = load_cookie()
    if cookie:
        return cookie
    return login(cfg)


def call_with_relogin(cfg, func_name, param):
    cookie = ensure_login(cfg)
    if not cookie:
        return None
    r = call(cfg, func_name, param, cookie)
    if r is not None and r.get("Result") == 10014:
        print("会话过期，重新登录", file=sys.stderr)
        try:
            os.remove(COOKIE_FILE)
        except OSError:
            pass
        cookie = login(cfg)
        if not cookie:
            return None
        r = call(cfg, func_name, param, cookie)
    return r


def norm_status(v):
    if isinstance(v, bool):
        return "up" if v else "down"
    if isinstance(v, (int, float)):
        if v == 1:
            return "up"
        if v == 0:
            return "down"
        return None
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("1", "up", "connected", "online", "yes", "true", "on"):
            return "up"
        if s in ("0", "down", "disconnected", "offline", "no", "false", "off"):
            return "down"
    return None


STATUS_FIELDS = ("status", "connect", "connected", "online", "link", "up", "state")
NAME_FIELDS = ("interface", "name", "wan", "id")


def find_wan_entry(data, wan):
    items = None
    if isinstance(data, dict):
        for key in ("wan_stat", "data", "list", "wan"):
            if isinstance(data.get(key), list):
                items = data[key]
                break
        if items is None:
            items = [data]
    elif isinstance(data, list):
        items = data
    else:
        return None
    for it in items:
        if not isinstance(it, dict):
            continue
        for nf in NAME_FIELDS:
            nv = it.get(nf)
            if isinstance(nv, str) and wan.lower() in nv.lower():
                return it
            if isinstance(nv, int) and str(nv) == wan:
                return it
    return None


def wan_status(cfg):
    # B方案（实测修正 2026-11-29）：homepage 的 TYPE=wan_stat 在本机爱快 3.7.19 上
    # 返回 Result=30006 "unknown TYPE (wan_stat)"，不可用；改用 lan ether_info，
    # 按 interface（wan1/wan2）找到对应网口，读它的 link（1=通，0=断）。
    # adsl3 光猫没接 UPS，停电时它断电，eth2 的 link 会变成 0。
    wan = cfg.get("IKUAI_WAN", "wan2")
    r = call_with_relogin(cfg, "lan", {"TYPE": "ether_info"})
    if r is None:
        return "unknown"
    if r.get("Result") not in (30000, 10000, 0):
        print(f"lan ether_info 失败 Result={r.get('Result')} ErrMsg={r.get('ErrMsg')}",
              file=sys.stderr)
        return "unknown"
    data = r.get("Data") or {}
    ether = data.get("ether_info")
    if not isinstance(ether, dict):
        print(f"ether_info 结构异常，原始数据：{json.dumps(data, ensure_ascii=False)[:500]}",
              file=sys.stderr)
        return "unknown"
    entry = None
    for _eth, info in ether.items():
        if isinstance(info, dict) and str(info.get("interface", "")).lower() == wan.lower():
            entry = info
            break
    if entry is None:
        print(f"ether_info 里没找到 interface={wan}，原始数据："
              f"{json.dumps(data, ensure_ascii=False)[:500]}", file=sys.stderr)
        return "unknown"
    st = norm_status(entry.get("link"))
    if st:
        return st
    print(f"{wan} 记录里没有可识别的 link 字段，原始记录："
          f"{json.dumps(entry, ensure_ascii=False)[:500]}", file=sys.stderr)
    return "unknown"


def main():
    if len(sys.argv) < 2:
        print("用法: check | probe", file=sys.stderr)
        return 2
    cfg = load_config()
    mode = sys.argv[1]
    if mode == "probe":
        cookie = ensure_login(cfg)
        print("登录：", "成功" if cookie else "失败")
        if not cookie:
            return 1
        for func_name, param in (
            ("lan", {"TYPE": "ether_info"}),
            ("wan", {}),
        ):
            r = call_with_relogin(cfg, func_name, param)
            print(f"===== {func_name} {param} =====")
            print(json.dumps(r, ensure_ascii=False, indent=2)[:8000])
        return 0
    if mode == "check":
        print(wan_status(cfg))
        return 0
    print("用法: check | probe", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
