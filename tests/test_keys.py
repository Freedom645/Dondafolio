"""キー入力の表示（/input/）: キーの割り当てと 1 打の取り出し、メッセージ。"""
import unittest

from donderfolio.adapters import protocol
from donderfolio.domain.keys import DON_LEFT, DON_RIGHT, KA_LEFT, KA_RIGHT, KeyMap, parse_keys

D, F, J, K, A = (ord(c) for c in "DFJKA")


class KeysTest(unittest.TestCase):

    def test_default_layout(self):
        self.assertEqual(parse_keys("dfjk"), {D: KA_LEFT, F: DON_LEFT, J: DON_RIGHT, K: KA_RIGHT})

    def test_invalid(self):
        for bad in ("DFJ", "DFJKL", "DDJK", "DF;K", "", None):
            with self.assertRaises(ValueError):
                parse_keys(bad)

    def test_only_the_moment_of_pressing_counts(self):
        """押しっぱなしのオートリピートは 1 打にしない。"""
        km = KeyMap()
        self.assertEqual(km.feed(F, True), DON_LEFT)
        self.assertIsNone(km.feed(F, True))           # オートリピート
        self.assertIsNone(km.feed(F, True))
        self.assertIsNone(km.feed(F, False))
        self.assertEqual(km.feed(F, True), DON_LEFT)

    def test_both_hands(self):
        km = KeyMap()
        self.assertEqual([km.feed(F, True), km.feed(J, True)], [DON_LEFT, DON_RIGHT])

    def test_other_keys_are_ignored_and_not_remembered(self):
        km = KeyMap()
        self.assertIsNone(km.feed(A, True))
        self.assertEqual(km.down, set())

    def test_message(self):
        m = protocol.input_hit(KA_RIGHT)
        self.assertEqual(m["type"], "input.hit")
        self.assertEqual(m["payload"], {"side": "kr"})

    def test_the_receiver_can_be_imported_anywhere(self):
        from donderfolio.infra import keyinput
        self.assertEqual(keyinput.RawKeyboard({F}, print).vkeys, {F})


if __name__ == "__main__":
    unittest.main()
