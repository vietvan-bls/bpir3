"""Mở cổng (port forwarding) cho thiết bị trong mạng LAN của board.

Hai cách, chọn từng cái hoặc cả hai:
  wan     — rule DNAT của firewall OpenWrt (uci firewall.redirect, src=wan → dest=lan). Máy ở mạng phía WAN của board
            (Wi-Fi nhà, 192.168.1.x) vào được <IP WAN của board>:<cổng>. Muốn từ Internet thì router nhà phải mở tiếp.
  tailnet — `tailscale serve --tcp <cổng> tcp://<ip>:<cổng>`: các máy của chủ trong Tailscale vào được
            100.121.201.107:<cổng> từ bất cứ đâu (chỉ TCP, không public Internet).
Rule của chức năng này có tên bắt đầu bằng "bpi:" để không đụng rule tự tạo trong LuCI.
Kèm theo: gán IP tĩnh (uci dhcp.host theo MAC) để thiết bị luôn giữ đúng IP đã mở cổng.
"""
import ipaddress
import json
import re
import subprocess

PREFIX = "bpi:"
# cổng board đang dùng (không cho chuyển đi kẻo mất web panel / SSH / MQTT / debug)
RESERVED = {22, 53, 67, 68, 80, 443, 1883, 2222, 3333, 3334, 4444, 4445, 8080, 8443, 41641}


def _run(cmd, timeout=20):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _uci_show(conf):
    out = {}
    for line in _run(["uci", "-q", "show", conf])[1].splitlines():
        m = re.match(rf"{conf}\.([^.=]+)(?:\.([^=]+))?=(.*)", line)
        if not m:
            continue
        sec, opt, val = m.groups()
        d = out.setdefault(sec, {})
        if opt is None:
            d[".type"] = val
        else:
            d[opt] = " ".join(v.strip("'") for v in re.findall(r"'[^']*'|\S+", val))
    return out


def _lan_net():
    ip = (_run(["uci", "-q", "get", "network.lan.ipaddr"])[1].split() or ["192.168.2.1"])[0]
    if "/" in ip:                      # OpenWrt mới: ipaddr dạng 192.168.2.1/24
        return ipaddress.ip_interface(ip)
    mask = _run(["uci", "-q", "get", "network.lan.netmask"])[1].strip() or "255.255.255.0"
    return ipaddress.ip_interface(f"{ip}/{mask}")


def _leases():
    """ip -> (mac, tên) từ DHCP lease và bảng ARP."""
    out = {}
    try:
        with open("/tmp/dhcp.leases", encoding="utf-8") as f:
            for ln in f:
                p = ln.split()
                if len(p) >= 4:
                    out[p[2]] = (p[1].lower(), "" if p[3] == "*" else p[3])
    except OSError:
        pass
    for ln in _run(["ip", "neigh", "show"])[1].splitlines():
        p = ln.split()
        if "lladdr" in p and p[0] not in out and ":" not in p[0]:   # chỉ IPv4
            out[p[0]] = (p[p.index("lladdr") + 1].lower(), "")
    return out


def _parse_ports(spec):
    """'5555, 5556, 6000-6002' -> [5555, 5556, 6000, 6001, 6002]"""
    ports = []
    for part in re.split(r"[,\s]+", str(spec or "").strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise ValueError(f"Cổng không hợp lệ: {part}")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if not (1 <= a <= b <= 65535) or b - a > 100:
            raise ValueError(f"Cổng không hợp lệ: {part}")
        ports += range(a, b + 1)
    if not ports:
        raise ValueError("Nhập ít nhất một cổng")
    bad = sorted(set(ports) & RESERVED)
    if bad:
        raise ValueError(f"Cổng {', '.join(map(str, bad))} board đang dùng, chọn cổng khác")
    return sorted(set(ports))


def _tailnet_ports():
    """{cổng: 'ip:cổng'} đang được tailscale serve chuyển tới máy trong LAN."""
    code, out = _run(["tailscale", "serve", "status", "--json"])
    try:
        j = json.loads(out) if code == 0 else {}
    except ValueError:
        return {}
    res = {}
    for port, h in (j.get("TCP") or {}).items():
        fwd = (h or {}).get("TCPForward") or ""
        if fwd and not fwd.startswith(("127.0.0.1", "localhost")):
            res[int(port)] = fwd
    return res


def status():
    fw = _uci_show("firewall")
    leases = _leases()
    rules = []
    for sec, d in fw.items():
        if d.get(".type") == "redirect" and d.get("name", "").startswith(PREFIX):
            ip = d.get("dest_ip", "")
            rules.append({"id": sec, "name": d["name"][len(PREFIX):].strip(), "ip": ip, "port": int(d.get("src_dport") or 0),
                          "dest_port": int(d.get("dest_port") or d.get("src_dport") or 0), "proto": d.get("proto", "tcp"),
                          "enabled": d.get("enabled", "1") != "0", "device": (leases.get(ip) or ("", ""))[1]})
    static = {d.get("ip"): {"id": s, "mac": d.get("mac", "").lower(), "name": d.get("name", "")}
              for s, d in _uci_show("dhcp").items() if d.get(".type") == "host" and d.get("ip")}
    wan_ip = ""
    code, out = _run(["ubus", "call", "network.interface.wwan", "status"])
    try:
        wan_ip = (json.loads(out).get("ipv4-address") or [{}])[0].get("address", "") if code == 0 else ""
    except ValueError:
        pass
    if not wan_ip:
        code, out = _run(["ubus", "call", "network.interface.wan", "status"])
        try:
            wan_ip = (json.loads(out).get("ipv4-address") or [{}])[0].get("address", "") if code == 0 else ""
        except ValueError:
            pass
    tn = _tailnet_ports()
    return {"rules": sorted(rules, key=lambda r: (r["ip"], r["port"])), "static": static, "wan_ip": wan_ip,
            "tailnet": [{"port": p, "to": t} for p, t in sorted(tn.items())], "tailnet_ip": _tailnet_ip(),
            "devices": [{"ip": ip, "mac": m, "name": n} for ip, (m, n) in sorted(
                        ((ip, v) for ip, v in leases.items() if _in_lan(ip)), key=lambda x: ipaddress.ip_address(x[0]))]}


def _tailnet_ip():
    code, out = _run(["tailscale", "ip", "-4"])
    return out.strip().splitlines()[0] if code == 0 and out.strip() else ""


def _in_lan(ip):
    try:
        a = ipaddress.ip_address(ip)
        return a.version == 4 and a in _lan_net().network
    except ValueError:
        return False


def _reload_firewall():
    code, out = _run(["/etc/init.d/firewall", "reload"], timeout=60)
    if code != 0:
        raise OSError("firewall reload lỗi: " + out.strip()[-300:])


def add(body):
    ip = str(body.get("ip", "")).strip()
    net = _lan_net()
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        raise ValueError("IP thiết bị không hợp lệ") from None
    if addr not in net.network or addr == net.ip or addr in (net.network.network_address, net.network.broadcast_address):
        raise ValueError(f"IP phải là một máy trong mạng LAN {net.network}")
    ports = _parse_ports(body.get("ports"))
    proto = {"tcp": "tcp", "udp": "udp", "both": "tcp udp", "tcp udp": "tcp udp"}.get(str(body.get("proto", "both")))
    if not proto:
        raise ValueError("Giao thức: tcp, udp hoặc both")
    name = re.sub(r"[^\w .-]", "", str(body.get("name", "")).strip())[:40] or ip
    want_wan, want_tn = body.get("wan", True) is not False, bool(body.get("tailnet"))
    if not want_wan and not want_tn:
        raise ValueError("Chọn ít nhất một cách mở: mạng WAN hoặc Tailscale")
    if want_wan:
        taken = {r["port"]: r for r in status()["rules"]}
        for p in ports:
            if p in taken and taken[p]["ip"] != ip:
                raise ValueError(f"Cổng {p} đã mở cho {taken[p]['ip']}")
        for p in ports:
            if p in taken:
                continue
            sec = _run(["uci", "add", "firewall", "redirect"])[1].strip()
            for k, v in (("name", f"{PREFIX} {name}"), ("src", "wan"), ("dest", "lan"), ("target", "DNAT"),
                         ("src_dport", str(p)), ("dest_ip", ip), ("dest_port", str(p))):
                _run(["uci", "set", f"firewall.{sec}.{k}={v}"])
            _run(["uci", "delete", f"firewall.{sec}.proto"])
            for pr in proto.split():
                _run(["uci", "add_list", f"firewall.{sec}.proto={pr}"])
        _run(["uci", "commit", "firewall"])
        _reload_firewall()
    tn_err = ""
    if want_tn:
        for p in ports:
            code, out = _run(["tailscale", "serve", "--bg", "--yes", f"--tcp={p}", f"tcp://{ip}:{p}"], timeout=30)
            if code != 0:
                tn_err = out.strip()[-200:]
    st = {}
    if body.get("static", True) is not False:
        st = make_static(ip, name)
    return {**status(), "static_added": st, "tailnet_error": tn_err}


def make_static(ip, name=""):
    """Giữ IP cố định cho thiết bị (dhcp host theo MAC). Đã có thì thôi."""
    for s, d in _uci_show("dhcp").items():
        if d.get(".type") == "host" and d.get("ip") == ip:
            return {"exists": True}
    mac = (_leases().get(ip) or ("", ""))[0]
    if not mac:
        return {"error": "Không thấy MAC của thiết bị (máy đang tắt?) nên chưa giữ IP cố định được"}
    sec = _run(["uci", "add", "dhcp", "host"])[1].strip()
    hn = re.sub(r"[^A-Za-z0-9-]", "-", name)[:32].strip("-") or "dev-" + ip.split(".")[-1]
    for k, v in (("name", hn), ("mac", mac), ("ip", ip)):
        _run(["uci", "set", f"dhcp.{sec}.{k}={v}"])
    _run(["uci", "commit", "dhcp"])
    _run(["/etc/init.d/dnsmasq", "reload"], timeout=30)
    return {"added": True, "mac": mac}


def delete(body):
    sec = str(body.get("id", ""))
    if sec:
        fw = _uci_show("firewall")
        d = fw.get(sec)
        if not d or d.get(".type") != "redirect" or not d.get("name", "").startswith(PREFIX):
            raise ValueError("Không có rule này (chỉ xóa được rule tạo ở đây)")
        _run(["uci", "delete", f"firewall.{sec}"])
        _run(["uci", "commit", "firewall"])
        _reload_firewall()
    tp = body.get("tailnet_port")
    if tp:
        p = int(tp)
        if p in RESERVED or p not in _tailnet_ports():
            raise ValueError("Không có cổng Tailscale này (chỉ xóa được cổng chuyển tới máy trong LAN)")
        _run(["tailscale", "serve", f"--tcp={p}", "off"], timeout=30)
    return status()
