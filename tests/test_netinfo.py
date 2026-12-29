"""LAN のアドレス調べと URL の組み立て。

**この PC に何の NIC があるかに依存させない。** 実際のアドレスを見るのは
1 件だけで、あとは `lan_addresses` を差し替えて確かめる。
"""
from __future__ import annotations

import unittest
from unittest import mock

from donderfolio.infra import netinfo

LAN = ["192.168.1.32", "10.0.0.5"]


def with_lan(addrs=LAN):
    return mock.patch.object(netinfo, "lan_addresses", return_value=list(addrs))


class Usable(unittest.TestCase):
    """見せてよいアドレスかどうか。"""

    def test_a_private_address_is_usable(self):
        for a in ("192.168.1.32", "10.0.0.5", "172.16.3.9"):
            self.assertTrue(netinfo._usable(a), a)

    def test_loopback_and_link_local_are_not(self):
        """169.254.x.x は DHCP に失敗したときに付く。案内しても届かない。"""
        for a in ("127.0.0.1", "169.254.10.1", "0.0.0.0", "224.0.0.1"):
            self.assertFalse(netinfo._usable(a), a)

    def test_junk_is_not(self):
        for a in ("", "localhost", "::1", "not an address"):
            self.assertFalse(netinfo._usable(a), a)


class HostKinds(unittest.TestCase):

    def test_any(self):
        self.assertTrue(netinfo.is_any("0.0.0.0"))
        self.assertFalse(netinfo.is_any("127.0.0.1"))
        self.assertFalse(netinfo.is_any("192.168.1.32"))

    def test_loopback(self):
        self.assertTrue(netinfo.is_loopback("127.0.0.1"))
        self.assertTrue(netinfo.is_loopback("localhost"))
        self.assertFalse(netinfo.is_loopback("192.168.1.32"))
        self.assertFalse(netinfo.is_loopback("0.0.0.0"))


class HostsFor(unittest.TestCase):

    def test_loopback_stays_alone(self):
        """**公開していないときは従来どおり。** ここを崩さない。"""
        with with_lan():
            self.assertEqual(netinfo.hosts_for("127.0.0.1"), ["127.0.0.1"])
            self.assertEqual(netinfo.hosts_for("localhost"), ["127.0.0.1"])

    def test_any_lists_the_lan_addresses_too(self):
        with with_lan():
            self.assertEqual(netinfo.hosts_for("0.0.0.0"),
                             ["127.0.0.1"] + LAN)

    def test_any_without_a_lan_address_is_just_loopback(self):
        """無線を切っている等で普通に起きる。空を扱えること。"""
        with with_lan([]):
            self.assertEqual(netinfo.hosts_for("0.0.0.0"), ["127.0.0.1"])

    def test_an_explicit_address_keeps_loopback_as_well(self):
        """その番地で待っていても、同じ PC からは localhost で開ける。"""
        with with_lan():
            self.assertEqual(netinfo.hosts_for("192.168.1.32"),
                             ["192.168.1.32", "127.0.0.1"])


class Urls(unittest.TestCase):

    def test_it_builds_browser_urls(self):
        with with_lan():
            self.assertEqual(
                netinfo.urls("0.0.0.0", 14516),
                ["http://127.0.0.1:14516/",
                 "http://192.168.1.32:14516/",
                 "http://10.0.0.5:14516/"])

    def test_a_path_is_kept(self):
        with with_lan([]):
            self.assertEqual(netinfo.urls("127.0.0.1", 14516, "/keycount/"),
                             ["http://127.0.0.1:14516/keycount/"])

    def test_lan_urls_drop_loopback(self):
        """スマホに読ませる QR は LAN の住所でないと届かない。"""
        with with_lan():
            self.assertEqual(netinfo.lan_urls("0.0.0.0", 14516),
                             ["http://192.168.1.32:14516/",
                              "http://10.0.0.5:14516/"])

    def test_lan_urls_are_empty_when_not_shared(self):
        with with_lan():
            self.assertEqual(netinfo.lan_urls("127.0.0.1", 14516), [])


class RealMachine(unittest.TestCase):
    """実際に引いてみる。**アドレスが 1 つも無いことも正常**。"""

    def test_whatever_comes_back_is_usable(self):
        for addr in netinfo.lan_addresses():
            self.assertTrue(netinfo._usable(addr), addr)

    def test_there_are_no_duplicates(self):
        got = netinfo.lan_addresses()
        self.assertEqual(len(got), len(set(got)), got)


if __name__ == "__main__":
    unittest.main()
