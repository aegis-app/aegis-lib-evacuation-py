"""契約テスト: Node 版 aegis-lib-evacuation との出力一致 (言語間契約)。

tests/fixtures/expected/ は Node 版 (dist ビルド) の変換器を実
フィクスチャへ通して得た出力そのもの。Python 版の出力
(to_dict() の辞書) がこれと完全一致することを固定する。
期待値の再生成は Node 版リポジトリで変換器をビルドし、
dist/src/convert.js の各パーサを実フィクスチャへ通して戻り値を
JSON 化する (手順は README 参照)。

📌 表現差の扱い:
- フィールド名は Node 版と同じ camelCase (to_dict が変換する)
- リストの並び順も含めて比較する (一覧は発表の新しい順、地区は
  ページの出現順で、両言語とも決定的)
"""

import json
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from aegis_lib_evacuation import (
    collapse_latest_by_city,
    parse_evac_detail_a,
    parse_evac_detail_b,
    parse_evac_detail_c,
    parse_miyagi_history_list,
    parse_saitama_area_json,
    parse_salesforce_history_list,
    parse_yahoo_evacuation_list,
)

FIXTURES = Path(__file__).parent / "fixtures"
EXPECTED = FIXTURES / "expected"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def expected(name: str):
    return json.loads((EXPECTED / name).read_text(encoding="utf-8"))


class NodeContractTest(unittest.TestCase):
    def test_salesforce一覧と市区町村ごとの最新が_node版と完全一致する(self):
        entries = parse_salesforce_history_list(fixture_text("evac-list-salesforce.html"))
        self.assertEqual([e.to_dict() for e in entries], expected("salesforce-list.json"))
        latest = collapse_latest_by_city(entries)
        self.assertEqual(
            [e.to_dict() for e in latest], expected("salesforce-list-latest.json")
        )

    def test_千葉一覧_訂正と取消が_node版と完全一致する(self):
        entries = parse_salesforce_history_list(fixture_text("evac-list-chiba.html"))
        self.assertEqual([e.to_dict() for e in entries], expected("salesforce-list-chiba.json"))

    def test_宮城一覧が_node版と完全一致する(self):
        entries = parse_miyagi_history_list(fixture_text("evac-list-miyagi.html"))
        self.assertEqual([e.to_dict() for e in entries], expected("miyagi-list.json"))

    def test_詳細a千葉が_node版と完全一致する(self):
        d = parse_evac_detail_a(fixture_text("evac-detail-a-chiba.html"))
        self.assertIsNotNone(d)
        assert d is not None
        self.assertEqual(d.to_dict(), expected("detail-a-chiba.json"))

    def test_詳細a神奈川が_node版と完全一致する(self):
        d = parse_evac_detail_a(fixture_text("evac-detail-a-kanagawa.html"))
        self.assertIsNotNone(d)
        assert d is not None
        self.assertEqual(d.to_dict(), expected("detail-a-kanagawa.json"))

    def test_詳細a群馬が_node版と完全一致する(self):
        d = parse_evac_detail_a(fixture_text("evac-detail-a-gunma.html"))
        self.assertIsNotNone(d)
        assert d is not None
        self.assertEqual(d.to_dict(), expected("detail-a-gunma.json"))

    def test_詳細b宮城が_node版と完全一致する(self):
        d = parse_evac_detail_b(fixture_text("evac-detail-b-miyagi.html"))
        self.assertIsNotNone(d)
        assert d is not None
        self.assertEqual(d.to_dict(), expected("detail-b-miyagi.json"))

    def test_詳細c長野が_node版と完全一致する(self):
        d = parse_evac_detail_c(fixture_text("evac-detail-c-nagano.html"))
        self.assertIsNotNone(d)
        assert d is not None
        self.assertEqual(d.to_dict(), expected("detail-c-nagano.json"))

    def test_埼玉の空jsonが_node版と完全一致する(self):
        self.assertEqual(
            [x.to_dict() for x in parse_saitama_area_json(fixture_text("evac-saitama-empty.json"))],
            expected("saitama-empty.json"),
        )

    def test_yahoo空状態が_node版と完全一致する(self):
        self.assertEqual(
            [e.to_dict() for e in parse_yahoo_evacuation_list(fixture_text("evac-yahoo-list-empty.html"))],
            expected("yahoo-list-empty.json"),
        )

    def test_yahoo避難所開設のみが_node版と完全一致する(self):
        self.assertEqual(
            [e.to_dict() for e in parse_yahoo_evacuation_list(fixture_text("evac-yahoo-list-shelter.html"))],
            expected("yahoo-list-shelter.json"),
        )

    def test_yahoo発令が_node版と完全一致する(self):
        self.assertEqual(
            [e.to_dict() for e in parse_yahoo_evacuation_list(fixture_text("evac-yahoo-list-issued.html"))],
            expected("yahoo-list-issued.json"),
        )


if __name__ == "__main__":
    unittest.main()
