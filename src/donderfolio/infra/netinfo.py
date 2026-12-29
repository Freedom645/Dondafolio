"""この PC のアドレスを調べ、配信の URL を組み立てる。

**2 PC 構成のために要る。** ゲームと Donderfolio を動かす PC と、OBS を動かす
PC が別のとき、ブラウザソースの URL は `127.0.0.1` では届かない。
LAN 側のアドレスを出して、そちらを OBS に貼ってもらう。

> **LAN に出すと、同じネットワークの誰でもプレイ履歴を読める。**
> 認証は持っていない。既定は localhost だけで、
> 明示的に公開したときにこのモジュールの出番になる。

アドレスの調べ方は 2 通りを合わせる。片方だけだと取りこぼす。

1. **外向きの UDP ソケットの自分側**。既定の経路で使われるアドレスが分かる。
   `connect` するだけで**パケットは飛ばない**ので、相手に届く必要はない
2. **ホスト名の名前解決**。仮想 NIC や複数 NIC のぶんも拾える

どちらもループバックとリンクローカル（169.254.x.x）は落とす。
"""
from __future__ import annotations

import ipaddress
import socket

# 経路を決めさせるためだけの相手。**パケットは飛ばない**（UDP の connect は
# 相手に何も送らない）。到達性も要らないので、この番地が生きている必要はない
_PROBE = ("192.0.2.1", 9)       # TEST-NET-1（文書用に予約された番地）

ANY_HOSTS = ("0.0.0.0", "", "*")


def _usable(addr):
    """LAN のアドレスとして見せてよいか。"""
    try:
        ip = ipaddress.IPv4Address(addr)
    except ValueError:
        return False
    return not (ip.is_loopback or ip.is_link_local or ip.is_unspecified
                or ip.is_multicast or ip.is_reserved)


def _primary():
    """既定の経路で使われる自分のアドレス。分からなければ None。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(_PROBE)
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def _by_hostname():
    """ホスト名から引ける IPv4 を全部。"""
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except (OSError, UnicodeError):
        return []
    return [i[4][0] for i in infos]


def lan_addresses():
    """この PC の LAN 側 IPv4。**既定の経路のものが先頭**。

    見つからなければ空。無線を切っている・仮想 NIC しか無い等で普通に起きるので、
    呼ぶ側は空を扱えるようにしておくこと。
    """
    out = []
    for addr in [_primary()] + _by_hostname():
        if addr and _usable(addr) and addr not in out:
            out.append(addr)
    return out


def is_any(host):
    """「どの NIC でも受ける」指定か（`0.0.0.0`）。"""
    return host in ANY_HOSTS


def is_loopback(host):
    if host in ("localhost",):
        return True
    try:
        return ipaddress.IPv4Address(host).is_loopback
    except ValueError:
        return False


def hosts_for(host):
    """待ち受け指定から、案内すべきホスト名の一覧を作る。

    - `0.0.0.0` … ループバックと、見つかった LAN のアドレス全部
    - ループバック … ループバックだけ（**従来どおり**）
    - それ以外 … その番地と、ループバック（同じ PC からも開けるので）
    """
    if is_any(host):
        return ["127.0.0.1"] + lan_addresses()
    if is_loopback(host):
        return ["127.0.0.1"]
    return [host, "127.0.0.1"]


def urls(host, port, path="/"):
    """ブラウザに貼る URL の一覧。並びは `hosts_for` と同じ。"""
    return [f"http://{h}:{port}{path}" for h in hosts_for(host)]


def lan_urls(host, port, path="/"):
    """上のうち、**他の PC やスマホから届くもの**だけ。"""
    return [u for u in urls(host, port, path)
            if not is_loopback(u.split("//", 1)[1].split(":", 1)[0])]
