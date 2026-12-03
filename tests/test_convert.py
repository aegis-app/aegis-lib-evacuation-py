"""テスト: 避難情報の変換 (Node 版 convert.test.ts の鏡像)。

フィクスチャはすべて 2026-11-30 に実ポータルから取得した実
ページの抜粋で、Node 版と同一のもの (tests/fixtures/) を使う:
- evac-list-salesforce.html: 神奈川県の一覧 (台風第25号)
- evac-list-empty.html: 同一覧の発表ゼロの実ページ
- evac-list-miyagi.html: 宮城県の一覧 (解除と発令が混在)
- evac-list-chiba.html: 千葉県の一覧 ([訂正] / [取消] を含む)
- evac-detail-a-*.html: 詳細A (千葉・神奈川・群馬)
- evac-detail-b-miyagi.html: 詳細B (宮城)
- evac-detail-c-nagano.html: 詳細C (長野)
- evac-saitama-empty.json: 埼玉県の地域別 JSON (発令なし = {})
- evac-yahoo-list-*.html: Yahoo!天気・災害 (空 / 避難所開設のみ / 発令)

📌 埼玉県の発令中 JSON は実物を取得できていないため、県の
表示用 JS (area.js) が読む形式どおりに組み立てた入力で検証
する (Node 版と同じ)。
📌 ハブのストア (applyEvacuationSnapshot) のテストは Node 版
でもハブ側に残るため、ここには含めない (SPLIT-PLAN §5)。
"""

import json
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from aegis_lib_evacuation import (
    collapse_latest_by_city,
    decode_html_entities,
    level_from_category,
    normalize_saitama_datetime,
    parse_evac_detail_a,
    parse_evac_detail_b,
    parse_evac_detail_c,
    parse_miyagi_history_list,
    parse_saitama_area_json,
    parse_salesforce_history_list,
    parse_yahoo_evacuation_list,
)

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class EntityDecodingTest(unittest.TestCase):
    def test_数値文字参照を復号する(self):
        self.assertEqual(decode_html_entities("&#36991;&#x96e3;"), "避難")
        self.assertEqual(decode_html_entities("a &amp; b"), "a & b")


class AlertLevelTest(unittest.TestCase):
    def test_区分名から法定の警戒レベルを導出する(self):
        self.assertEqual(level_from_category("緊急安全確保"), 5)
        self.assertEqual(level_from_category("避難指示"), 4)
        self.assertEqual(level_from_category("高齢者等避難"), 3)
        self.assertEqual(level_from_category("避難準備・高齢者等避難開始"), 3)
        self.assertEqual(level_from_category("避難勧告"), 4)
        self.assertIsNone(level_from_category("その他"))


class SalesforceListTest(unittest.TestCase):
    def test_新しい順に状態と詳細リンクつきで読む(self):
        entries = parse_salesforce_history_list(fixture_text("evac-list-salesforce.html"))
        self.assertEqual(len(entries), 16)
        self.assertEqual(
            entries[0].to_dict(),
            {
                "cityName": "横須賀市",
                "status": "lifted",
                "announcedAt": "2026/10/05 10:00",
                "headline": "令和8年台風第25号",
                "detailPath": "/PUB_VF_Detail_Hinan?pid=a3ihA00000018oLQAQ",
            },
        )
        self.assertTrue(any(e.status == "issued" for e in entries))

    def test_発表ゼロの年ページは空(self):
        self.assertEqual(parse_salesforce_history_list(fixture_text("evac-list-empty.html")), [])

    def test_市区町村ごとに最新の発表だけを残す(self):
        latest = collapse_latest_by_city(
            parse_salesforce_history_list(fixture_text("evac-list-salesforce.html"))
        )
        yokosuka = next(e for e in latest if e.city_name == "横須賀市")
        self.assertEqual(yokosuka.status, "lifted")  # 最新 (10/05) は解除
        naka = next(e for e in latest if e.city_name == "横浜市中区")
        self.assertEqual(naka.status, "issued")


class SalesforceChibaTest(unittest.TestCase):
    def test_訂正は市区町村名へ畳み_取消は効果を反転する(self):
        entries = parse_salesforce_history_list(fixture_text("evac-list-chiba.html"))
        # 📌 [訂正]南房総市 の発令は 南房総市 の発表として同一視される
        self.assertTrue(all("[" not in e.city_name for e in entries))
        corrected = next(
            e for e in entries if e.city_name == "南房総市" and e.announced_at == "2026/11/05 01:05"
        )
        self.assertEqual(corrected.status, "issued")
        # 📌 [取消]八千代市 の「発令」は取消により解除扱いになる
        cancelled = next(e for e in entries if e.city_name == "八千代市")
        self.assertEqual(cancelled.status, "lifted")
        latest = collapse_latest_by_city(entries)
        self.assertTrue(all(e.status == "lifted" for e in latest))


class MiyagiListTest(unittest.TestCase):
    def test_表形式の一覧を年月日表記で読む(self):
        entries = parse_miyagi_history_list(fixture_text("evac-list-miyagi.html"))
        self.assertGreaterEqual(len(entries), 4)
        self.assertEqual(
            entries[0].to_dict(),
            {
                "cityName": "山元町",
                "status": "lifted",
                "announcedAt": "2025/12/12 14:35",
                "headline": "2025年12月12日_震度4",
                "detailPath": "/P_PUB_VF_EvaInfoDetails?pid=a55RA000018cl0oYAA&type=&year=2025&city=",
            },
        )
        latest = collapse_latest_by_city(entries)
        self.assertTrue(all(e.status == "lifted" for e in latest))


class DetailATest(unittest.TestCase):
    def test_千葉_明記レベルと総数を読む(self):
        d = parse_evac_detail_a(fixture_text("evac-detail-a-chiba.html"))
        self.assertIsNotNone(d)
        assert d is not None
        self.assertEqual(d.city_name, "市原市")
        self.assertEqual(d.headline, "令和8年台風第25号")
        self.assertEqual(d.announced_at, "2026/09/21 06:49")
        self.assertEqual(len(d.districts), 8)
        self.assertEqual(
            d.districts[0].to_dict(),
            {
                "name": "南総地区の土砂災害警戒区域及び土砂災害のおそれのある箇所",
                "category": "避難指示",
                "level": 4,  # 全角数字の「レベル４」を読む
                "status": "issued",
                "issuedAt": "2026/09/21 00:20",
                "households": 963,
                "people": 1849,
            },
        )
        self.assertEqual(d.total_households, 34388)
        self.assertEqual(d.total_people, 64484)

    def test_神奈川_括弧書きレベルと不明な数を_noneで読む(self):
        d = parse_evac_detail_a(fixture_text("evac-detail-a-kanagawa.html"))
        self.assertIsNotNone(d)
        assert d is not None
        self.assertEqual(d.city_name, "綾瀬市")
        self.assertEqual(len(d.districts), 3)
        elder = next(x for x in d.districts if x.category == "高齢者等避難")
        self.assertEqual(elder.level, 3)
        self.assertIsNone(elder.households)  # 「対象世帯数:－」は不明
        self.assertIsNone(elder.people)
        self.assertEqual(d.total_households, 22)
        self.assertEqual(d.total_people, 40)

    def test_群馬_レベルを区分から導出し市区町村名の前置を除く(self):
        d = parse_evac_detail_a(fixture_text("evac-detail-a-gunma.html"))
        self.assertIsNotNone(d)
        assert d is not None
        self.assertEqual(d.city_name, "太田市")
        self.assertEqual(len(d.districts), 35)
        self.assertTrue(all(not x.name.startswith("太田市") for x in d.districts))
        self.assertEqual(d.districts[0].name, "中江田南下江田")
        self.assertEqual(d.districts[0].level, 3)  # 高齢者等避難 (レベル明記なし)
        self.assertTrue(any(x.level == 4 for x in d.districts))  # 避難指示の地区


class DetailBTest(unittest.TestCase):
    def test_宮城_dl形式の地区と導出レベルを読む(self):
        d = parse_evac_detail_b(fixture_text("evac-detail-b-miyagi.html"))
        self.assertIsNotNone(d)
        assert d is not None
        self.assertEqual(d.city_name, "仙台市宮城野区")
        self.assertEqual(d.headline, "2025年12月08日_震度5弱")
        self.assertEqual(len(d.districts), 1)
        self.assertEqual(
            d.districts[0].to_dict(),
            {
                "name": "海岸線や河口",
                "category": "避難指示",
                "level": 4,
                "status": "issued",
                "issuedAt": "2025/12/08 23:23",
                "households": None,  # 「－世帯」は不明
                "people": None,
            },
        )
        self.assertEqual(d.total_households, 0)
        self.assertEqual(d.total_people, 0)


class DetailCTest(unittest.TestCase):
    def test_長野_表形式の地区を読む(self):
        d = parse_evac_detail_c(fixture_text("evac-detail-c-nagano.html"))
        self.assertIsNotNone(d)
        assert d is not None
        self.assertEqual(d.city_name, "木曽町")
        self.assertEqual(d.headline, "2026年09月09日 大雨・土砂")
        self.assertEqual(d.announced_at, "2026/09/09 19:01")
        self.assertEqual(
            [x.to_dict() for x in d.districts],
            [
                {
                    "name": "開田高原柳又地区",  # 「木曽町」の前置を除去
                    "category": "避難指示",
                    "level": 4,
                    "status": "issued",
                    "issuedAt": "2026/09/09 15:40",
                    "households": None,  # 世帯数セルが空
                    "people": 4,
                }
            ],
        )


class StructureGuardTest(unittest.TestCase):
    def test_salesforce_目印も発表も無いページは例外(self):
        with self.assertRaises(ValueError):
            parse_salesforce_history_list("<html><body>maintenance</body></html>")
        with self.assertRaises(ValueError):
            parse_salesforce_history_list("")
        # 📌 発表なしの目印 (nullResult) がある実フィクスチャは正当な0件
        self.assertEqual(parse_salesforce_history_list(fixture_text("evac-list-empty.html")), [])

    def test_miyagi_認識できないページと壊れた断片は例外(self):
        with self.assertRaises(ValueError):
            parse_miyagi_history_list("<html><body>maintenance</body></html>")
        # 📌 発表の断片 (ann_date) があるのに読み取れない場合も形式変更
        with self.assertRaises(ValueError):
            parse_miyagi_history_list(
                '<span class="ann_date">2026年11月30日 10時00分</span> broken layout'
            )

    def test_saitama_壊れた形は例外_空オブジェクトは正当(self):
        with self.assertRaises(ValueError):
            parse_saitama_area_json('{"error":"not found"}')
        with self.assertRaises(ValueError):
            parse_saitama_area_json('{"EvacuationInfo":{}}')
        with self.assertRaises(ValueError):
            parse_saitama_area_json("[1,2,3]")
        self.assertEqual(parse_saitama_area_json("{}"), [])
        self.assertEqual(parse_saitama_area_json('{"EvacuationInfo":[]}'), [])


class SaitamaJsonTest(unittest.TestCase):
    def test_実物の空オブジェクトは発表なし(self):
        self.assertEqual(parse_saitama_area_json(fixture_text("evac-saitama-empty.json")), [])

    def test_area_jsのスキーマで発令を読む(self):
        payload = json.dumps(
            {
                "articleInfo": {"dispNumberInfo": 1},
                "EvacuationInfo": [
                    {
                        "IssueInfo": {"municipality": {"code": "112194"}},
                        "process": {"segment": "発令", "IssueDatetime": "2026/08/13 05:42"},
                    }
                ],
            }
        )
        self.assertEqual(
            [x.to_dict() for x in parse_saitama_area_json(payload)],
            [
                {
                    "cityCode6": "112194",
                    "cityName": None,
                    "segment": "発令",
                    "issuedAt": "2026/08/13 05:42",
                }
            ],
        )

    def test_日時表記を正規化する(self):
        self.assertEqual(normalize_saitama_datetime("2026/08/13 05:42"), "2026/08/13 05:42")
        self.assertEqual(normalize_saitama_datetime("2026年08月13日 05時42分"), "2026/08/13 05:42")
        self.assertEqual(normalize_saitama_datetime("2026-08-12T20:42:00.000Z"), "2026/08/13 05:42")
        self.assertIsNone(normalize_saitama_datetime("不明"))


class YahooListTest(unittest.TestCase):
    def test_空状態は発表なし(self):
        self.assertEqual(parse_yahoo_evacuation_list(fixture_text("evac-yahoo-list-empty.html")), [])

    def test_避難所開設のみはレベルなしで載る(self):
        entries = parse_yahoo_evacuation_list(fixture_text("evac-yahoo-list-shelter.html"))
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].city_name, "島本町")
        self.assertEqual(entries[0].badges, ["避難所開設"])
        # 📌 避難所開設は避難の発令ではないためレベルは None
        self.assertIsNone(entries[0].max_level)

    def test_発令バッジは警戒レベルに対応する(self):
        entries = parse_yahoo_evacuation_list(fixture_text("evac-yahoo-list-issued.html"))
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].city_name, "島本町")
        self.assertEqual(entries[0].max_level, 4)  # 避難指示
        self.assertIn("避難指示", entries[0].badges)
        self.assertIn("避難所開設", entries[0].badges)  # 開設バッジが併記されても拾う

    def test_レベル5と3のバッジも対応する(self):
        html = """<section id="citylist"><ul class="detail">
      <li><a href="/evacuation/01/01100/"><span class="area">札幌市</span>
        <span class="icon"><span class="icoEvacOrder">緊急安全確保</span></span></a></li>
      <li><a href="/evacuation/01/01202/"><span class="area">函館市</span>
        <span class="icon"><span class="icoEvacOrder">高齢者等避難</span></span></a></li>
    </ul></section>"""
        entries = parse_yahoo_evacuation_list(html)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].max_level, 5)
        self.assertEqual(entries[1].max_level, 3)

    def test_認識できないページは全解除と誤認せず例外(self):
        with self.assertRaises(ValueError):
            parse_yahoo_evacuation_list("<html><body>メンテナンス中</body></html>")
        # 📌 一覧セクションがあるのに市区町村リンクが読めない場合も形式変更として例外
        with self.assertRaises(ValueError):
            parse_yahoo_evacuation_list('<section id="citylist"><p>準備中</p></section>')


if __name__ == "__main__":
    unittest.main()
