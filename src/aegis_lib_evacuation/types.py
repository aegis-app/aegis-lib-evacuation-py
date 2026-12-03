"""避難情報のイベント型 (Node 版 aegis-lib-evacuation の types の Python 版)。

📌 封筒 (A2sEventBase) を含むフィールド名・規則は Node 版と同一に
保ち、`to_dict()` は Node 版のオブジェクトと同じ camelCase の
フィールド名で辞書を返す (言語間契約。tests/test_contract.py で
Node 版の出力と一致することを固定している)。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


@dataclass
class EvacuationDistrict:
    """地区別の内訳 (Node 版 EvacuationDistrict 相当)。"""

    # 📍 地区名 (ポータル表記。市区町村名の接頭辞は取り除いてある)
    name: str
    # 📌 区分名 (緊急安全確保 / 避難指示 / 高齢者等避難 など原表記)
    category: str
    # ⚠️ 警戒レベル (3=高齢者等避難 / 4=避難指示 / 5=緊急安全確保)。
    # ページに明記があればその値、無ければ区分名から導出する。
    # どちらでも決まらない場合は None
    level: int | None
    # 📌 この地区の状態 (発令中 / 解除済み)
    status: Literal["issued", "lifted"]
    # 🕐 この地区の発令・解除日時 (JST 表記 "2026/11/05 08:00")。
    # ポータルに無い場合は None
    issued_at: str | None
    # 👥 対象世帯数。ポータルが数値を出さない場合は None
    households: int | None
    # 👥 対象人数。ポータルが数値を出さない場合は None
    people: int | None

    def to_dict(self) -> dict:
        """Node 版のオブジェクトと同一形状 (camelCase) の辞書。"""
        return {
            "name": self.name,
            "category": self.category,
            "level": self.level,
            "status": self.status,
            "issuedAt": self.issued_at,
            "households": self.households,
            "people": self.people,
        }


@dataclass
class EvacuationDraft:
    """避難情報イベントの下書き (封筒の id / source / sources /
    received_at / updated_at を除いたもの。Node 版 EvacuationDraft
    相当)。
    """

    kind: Literal["evacuation"]
    # 🌍 同一視キー ("evacuation:<都道府県コード2桁>:<市区町村
    # コードまたは市区町村名>")
    key: str
    # 📍 都道府県コード (JIS X 0401 の2桁、例 "12")
    pref_code: str
    # 📍 都道府県名 (例 "千葉県")
    pref_name: str
    # 📍 市区町村コード (JIS X 0402 の5桁)。ポータルがコードを
    # 出さない県では "" (同一視キーは市区町村名になる)
    city_code: str
    # 📍 市区町村名 (例 "市原市"。宮城県は区単位 "仙台市宮城野区")
    city_name: str
    # 📌 全体状態。ストアに保持されるのは常に "issued" で、
    # "lifted" はハブのストアが配信専用に生成する
    status: Literal["issued", "lifted"]
    # ⚠️ 発令中の地区の最大警戒レベル。レベルが読み取れない
    # 場合は None (解除イベントでも None)
    max_level: int | None
    # 📰 災害名・見出し (例 "令和8年台風第25号")。ポータルに
    # 無い場合は ""
    headline: str
    # 🕐 最新の発表日時 (JST 表記)。代表時刻 time と同じ値
    announced_at: str | None
    # 🕐 代表時刻 (= announced_at)。不明な場合は ""
    time: str
    # 📋 地区別の内訳。埼玉県 (JSON ビューには地区情報が無い)
    # では空リストになる
    districts: list[EvacuationDistrict] = field(default_factory=list)
    # 👥 対象世帯数の合計 (詳細ページの総数)。読み取れない場合は None
    total_households: int | None = None
    # 👥 対象人数の合計 (詳細ページの総数)。読み取れない場合は None
    total_people: int | None = None
    # ✅ 公式ポータル由来であることの標識。公式ポータル経由は
    # True、Yahoo!天気・災害経由は False
    official: bool = True
    # 🔗 参照した詳細ページ (埼玉県は JSON ビュー) の URL。
    # Yahoo 経由では県別一覧ページの URL
    source_url: str = ""

    def to_dict(self) -> dict:
        """Node 版のオブジェクトと同一形状 (camelCase) の辞書。"""
        return {
            "kind": self.kind,
            "key": self.key,
            "prefCode": self.pref_code,
            "prefName": self.pref_name,
            "cityCode": self.city_code,
            "cityName": self.city_name,
            "status": self.status,
            "maxLevel": self.max_level,
            "headline": self.headline,
            "announcedAt": self.announced_at,
            "time": self.time,
            "districts": [d.to_dict() for d in self.districts],
            "totalHouseholds": self.total_households,
            "totalPeople": self.total_people,
            "official": self.official,
            "sourceUrl": self.source_url,
        }


@dataclass
class EvacuationEvent(EvacuationDraft):
    """避難情報イベント (封筒つき。Node 版 EvacuationEvent 相当)。

    封筒フィールド (id / source / sources / received_at /
    updated_at) はハブのストアが割り当てるため、下書き
    (EvacuationDraft) には含まれない。
    """

    id: str = ""
    source: str = ""
    sources: tuple[str, ...] = ()
    received_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict:
        base = super().to_dict()
        return {
            "kind": base["kind"],
            "id": self.id,
            "key": base["key"],
            "source": self.source,
            "sources": list(self.sources),
            **{k: v for k, v in base.items() if k not in ("kind", "key")},
            "receivedAt": self.received_at,
            "updatedAt": self.updated_at,
        }
