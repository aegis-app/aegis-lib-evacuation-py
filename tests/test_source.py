"""テスト: 避難情報ソース (Node 版 source.test.ts の鏡像)。

取得関数は差し替え、フィクスチャ (2026-11-30 取得の実ページ
抜粋) を URL で振り分けて返す。詳細ページは県をまたいで共通の
フィクスチャを返すため、市区町村名は一覧側、地区内訳は詳細側
という合成になる (実運用では同一県内で完結する。Node 版と同じ)。
"""

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

import _bootstrap  # noqa: F401
from aegis_lib_evacuation import (
    ALL_PREFECTURES,
    EVAC_PREFECTURES,
    YAHOO_EVAC_EXCLUDED_PREF_CODES,
    YAHOO_EVAC_PREFECTURES,
    EvacuationSource,
    YahooEvacuationSource,
    miyagi_list_years,
    salesforce_list_years,
    yahoo_evacuation_url,
)

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


KANAGAWA = next(p for p in EVAC_PREFECTURES if p.slug == "kanagawa")
MIYAGI = next(p for p in EVAC_PREFECTURES if p.slug == "miyagi")
SAITAMA = next(p for p in EVAC_PREFECTURES if p.slug == "saitama")

# 🕐 2026-11-30 (JST) 固定。Salesforce 一覧は 2026年度を引く
NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)


def stub_fetch(routes, calls):
    def fetch(url: str) -> str:
        calls.append(url)
        body = routes(url)
        if body is None:
            raise RuntimeError(f"no route: {url}")
        return body

    return fetch


class ListPeriodTest(unittest.TestCase):
    def test_salesforceの年度は4月に切り替わり4月は前年度も引く(self):
        self.assertEqual(salesforce_list_years(datetime(2026, 11, 30, tzinfo=timezone.utc)), [2026])
        self.assertEqual(salesforce_list_years(datetime(2027, 1, 15, tzinfo=timezone.utc)), [2026])
        self.assertEqual(
            salesforce_list_years(datetime(2027, 4, 1, tzinfo=timezone.utc)), [2027, 2026]
        )

    def test_miyagiの暦年は1月に前年も引く(self):
        self.assertEqual(miyagi_list_years(datetime(2026, 11, 30, tzinfo=timezone.utc)), [2026])
        self.assertEqual(miyagi_list_years(datetime(2027, 1, 10, tzinfo=timezone.utc)), [2027, 2026])


class SalesforceCrawlTest(unittest.TestCase):
    def test_発令中の市区町村に詳細の地区内訳が付き_詳細は発表単位でキャッシュする(self):
        calls: list[str] = []

        def routes(url: str):
            if "K_PUB_VF_HinanKankokuList" in url:
                return fixture_text("evac-list-salesforce.html")
            if "PUB_VF_Detail_Hinan" in url:
                return fixture_text("evac-detail-a-kanagawa.html")
            return None

        source = EvacuationSource(
            fetch_text=stub_fetch(routes, calls), prefectures=[KANAGAWA], now=lambda: NOW
        )
        snap1 = source.fetch_snapshot()
        self.assertEqual(snap1.fetched_scopes, ["14"])
        # 📌 フィクスチャの一覧で最新が発令なのは 横浜市中区・横浜市戸塚区
        cities = sorted(d.city_name for d in snap1.drafts)
        self.assertEqual(cities, ["横浜市中区", "横浜市戸塚区"])
        draft = snap1.drafts[0]
        self.assertEqual(draft.key, f"evacuation:14:{draft.city_name}")
        self.assertEqual(draft.pref_name, "神奈川県")
        self.assertEqual(draft.status, "issued")
        self.assertTrue(draft.official)
        self.assertEqual(len(draft.districts), 3)  # 詳細フィクスチャの地区内訳
        self.assertEqual(draft.max_level, 4)
        detail_calls1 = len([u for u in calls if "Detail_Hinan" in u])
        self.assertEqual(detail_calls1, 2)  # 発令中の2市区町村分だけ詳細を取る
        # 📌 2回目の巡回では同じ発表の詳細を取り直さない (キャッシュ)
        snap2 = source.fetch_snapshot()
        self.assertEqual(len(snap2.drafts), 2)
        self.assertEqual(len([u for u in calls if "Detail_Hinan" in u]), 2)

    def test_一覧の取得失敗は県をスコープから外す(self):
        def fetch(url: str) -> str:
            raise RuntimeError("network down")

        source = EvacuationSource(fetch_text=fetch, prefectures=[KANAGAWA], now=lambda: NOW)
        snap = source.fetch_snapshot()
        self.assertEqual(snap.drafts, [])
        self.assertEqual(snap.fetched_scopes, [])

    def test_形式変更の一覧も県をスコープから外す_判断記録37(self):
        # 🛡️ 取得はできたが形式を認識できないページは「発令なし」と
        # 誤認させない。その県は差分対象から外れ、発令中の市区町村が
        # 誤って解除扱いにならない
        def routes(url: str):
            if "K_PUB_VF_HinanKankokuList" in url:
                return "<html><body>redesigned</body></html>"
            return None

        source = EvacuationSource(
            fetch_text=stub_fetch(routes, []), prefectures=[KANAGAWA], now=lambda: NOW
        )
        snap = source.fetch_snapshot()
        self.assertEqual(snap.drafts, [])
        self.assertEqual(snap.fetched_scopes, [])

    def test_詳細の取得失敗でも一覧情報で下書きする(self):
        def routes(url: str):
            if "K_PUB_VF_HinanKankokuList" in url:
                return fixture_text("evac-list-salesforce.html")
            return None  # 詳細はすべて失敗させる

        source = EvacuationSource(
            fetch_text=stub_fetch(routes, []), prefectures=[KANAGAWA], now=lambda: NOW
        )
        snap = source.fetch_snapshot()
        self.assertEqual(snap.fetched_scopes, ["14"])
        self.assertEqual(len(snap.drafts), 2)
        self.assertTrue(all(len(d.districts) == 0 for d in snap.drafts))
        # 📌 見出しは一覧側の発表から補う (詳細が無い分の代替)
        self.assertTrue(all(d.headline != "" for d in snap.drafts))
        self.assertTrue(
            all(
                d.headline == "2026年9月20日神奈川県大雨警報（レベル3大雨警報）南部・北部"
                for d in snap.drafts
            )
        )


class MiyagiCrawlTest(unittest.TestCase):
    def test_最新が全て解除なら下書きは無いがスコープは残る(self):
        def routes(url: str):
            if "P_PUB_VF_HinanList" in url:
                return fixture_text("evac-list-miyagi.html")
            if "P_PUB_VF_EvaInfoDetails" in url:
                return fixture_text("evac-detail-b-miyagi.html")
            return None

        source = EvacuationSource(
            fetch_text=stub_fetch(routes, []), prefectures=[MIYAGI], now=lambda: NOW
        )
        snap = source.fetch_snapshot()
        self.assertEqual(snap.fetched_scopes, ["04"])
        self.assertEqual(snap.drafts, [])


class YahooCoverageTest(unittest.TestCase):
    def test_yahoo対象は公式6県を除く全都道府県(self):
        self.assertEqual(len(ALL_PREFECTURES), 47)
        # 📌 除外は公式対応表 (EVAC_PREFECTURES) から導出される一箇所だけ
        self.assertEqual(
            sorted(YAHOO_EVAC_EXCLUDED_PREF_CODES),
            sorted(p.pref_code for p in EVAC_PREFECTURES),
        )
        self.assertEqual(sorted(YAHOO_EVAC_EXCLUDED_PREF_CODES), ["04", "10", "11", "12", "14", "20"])
        self.assertEqual(len(YAHOO_EVAC_PREFECTURES), 41)
        for code in YAHOO_EVAC_EXCLUDED_PREF_CODES:
            self.assertTrue(all(p.pref_code != code for p in YAHOO_EVAC_PREFECTURES))


class YahooCrawlTest(unittest.TestCase):
    OSAKA = next(p for p in YAHOO_EVAC_PREFECTURES if p.pref_code == "27")
    TOKYO = next(p for p in YAHOO_EVAC_PREFECTURES if p.pref_code == "13")

    def test_発令中の市区町村は市区町村名キーの非公式下書きになる(self):
        def routes(url: str):
            if url == yahoo_evacuation_url("27"):
                return fixture_text("evac-yahoo-list-issued.html")
            return None

        source = YahooEvacuationSource(fetch_text=stub_fetch(routes, []), prefectures=[self.OSAKA])
        snap = source.fetch_snapshot()
        self.assertEqual(snap.fetched_scopes, ["27"])
        self.assertEqual(len(snap.drafts), 1)
        d = snap.drafts[0]
        self.assertEqual(d.key, "evacuation:27:島本町")
        self.assertEqual(d.pref_name, "大阪府")
        self.assertEqual(d.city_code, "")
        self.assertEqual(d.status, "issued")
        self.assertEqual(d.max_level, 4)
        self.assertFalse(d.official)
        self.assertEqual(d.source_url, "https://crisis.yahoo.co.jp/evacuation/27/")
        # 📌 県別ページに無い情報は空で埋める (推測で埋めない)
        self.assertIsNone(d.announced_at)
        self.assertEqual(d.districts, [])
        self.assertEqual(d.headline, "")

    def test_避難所開設のみと空の県は取得できても下書きしない(self):
        def routes(url: str):
            if url == yahoo_evacuation_url("27"):
                return fixture_text("evac-yahoo-list-shelter.html")
            if url == yahoo_evacuation_url("13"):
                return fixture_text("evac-yahoo-list-empty.html")
            return None

        source = YahooEvacuationSource(
            fetch_text=stub_fetch(routes, []), prefectures=[self.OSAKA, self.TOKYO]
        )
        snap = source.fetch_snapshot()
        self.assertEqual(sorted(snap.fetched_scopes), ["13", "27"])
        self.assertEqual(snap.drafts, [])

    def test_失敗と形式認識できない県はスコープから外れる(self):
        def routes(url: str):
            if url == yahoo_evacuation_url("27"):
                return "<html><body>メンテナンス中</body></html>"
            return None  # 東京は取得自体が失敗する

        source = YahooEvacuationSource(
            fetch_text=stub_fetch(routes, []), prefectures=[self.OSAKA, self.TOKYO]
        )
        snap = source.fetch_snapshot()
        self.assertEqual(snap.drafts, [])
        self.assertEqual(snap.fetched_scopes, [])

    def test_既定の巡回は公式県を決して引かない(self):
        calls: list[str] = []

        def routes(url: str):
            if url.startswith("https://crisis.yahoo.co.jp/evacuation/"):
                return fixture_text("evac-yahoo-list-empty.html")
            return None

        source = YahooEvacuationSource(fetch_text=stub_fetch(routes, calls))
        snap = source.fetch_snapshot()
        self.assertEqual(len(snap.fetched_scopes), 41)
        self.assertEqual(len(calls), 41)
        for code in YAHOO_EVAC_EXCLUDED_PREF_CODES:
            self.assertNotIn(yahoo_evacuation_url(code), calls)


class SaitamaCrawlTest(unittest.TestCase):
    def test_空のjsonビューは下書きなし(self):
        def routes(url: str):
            if "/json-files/bousai_view/" in url:
                return fixture_text("evac-saitama-empty.json")
            return None

        source = EvacuationSource(
            fetch_text=stub_fetch(routes, []), prefectures=[SAITAMA], now=lambda: NOW
        )
        snap = source.fetch_snapshot()
        self.assertEqual(snap.drafts, [])
        self.assertEqual(snap.fetched_scopes, ["11"])

    def test_発令中の市区町村はjisコードキーの下書きになる(self):
        # 📌 発令中の実 JSON は取得できていないため、県の area.js が
        # 読む形式どおりに組み立てた入力を使う (convert 側テストと同様)
        active = json.dumps(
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

        def routes(url: str):
            if "evacuation_kenou_area.json" in url:
                return active
            if "/json-files/bousai_view/" in url:
                return "{}"
            return None

        source = EvacuationSource(
            fetch_text=stub_fetch(routes, []), prefectures=[SAITAMA], now=lambda: NOW
        )
        snap = source.fetch_snapshot()
        self.assertEqual(len(snap.drafts), 1)
        d = snap.drafts[0]
        self.assertEqual(d.key, "evacuation:11:11219")  # 6桁コードの先頭5桁が JIS
        self.assertEqual(d.city_code, "11219")
        self.assertEqual(d.city_name, "上尾市")  # コード→名称表で補完
        self.assertEqual(d.announced_at, "2026/08/13 05:42")
        self.assertEqual(d.districts, [])  # JSON ビューに地区内訳は無い

    def test_地域ビューの一部失敗で県全体を外す(self):
        def routes(url: str):
            if "evacuation_tone_area.json" in url:
                return None  # 利根地域だけ失敗
            if "/json-files/bousai_view/" in url:
                return "{}"
            return None

        source = EvacuationSource(
            fetch_text=stub_fetch(routes, []), prefectures=[SAITAMA], now=lambda: NOW
        )
        snap = source.fetch_snapshot()
        self.assertEqual(snap.fetched_scopes, [])


if __name__ == "__main__":
    unittest.main()
