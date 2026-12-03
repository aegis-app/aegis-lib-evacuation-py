"""避難情報の変換 (都道府県防災ポータル) (Python 版)。

Node 版 aegis-lib-evacuation の convert.ts の移植。避難情報は
市区町村長が発令し、気象庁防災情報XML には含まれない。公式の
受け口は都道府県防災ポータルで、第1期は Salesforce 共通基盤
(Visualforce 公開ページ) の5県と、独自 CMS の埼玉県を対象に
する (判断記録 10)。第3期は公式未対応県の受け皿として
Yahoo!天気・災害の県別ページも読む (判断記録 12)。取得は
source が担い、ここは純粋な変換だけを行う。

📌 形式の詳細 (一覧 <dl> 形式・宮城の表形式・詳細A/B/C・埼玉
JSON・Yahoo 県別ページ) は Node 版 convert.ts の冒頭コメントが
正。フィクスチャは 2026-11-30 に実ページから取得した抜粋で
Node 版と同一のものを同梱する。

📌 Node 版との表現差 (意図的に残したもの):
- 形式を認識できない応答への例外は ValueError (Node 版は
  Error) で、文面は Node 版と同一に保つ
- normalize_saitama_datetime の ISO 8601 以外の旧来表記は
  受け付けない (JavaScript の Date.parse は実行環境の
  タイムゾーンで解釈するなど環境依存のため)。タイムゾーンの
  無い ISO 表記は JST として解釈する
- 数値文字参照のコードポイントが有効範囲外 (0x10FFFF 超) の
  場合、Node 版は例外にするが本移植は参照文字列のまま残す
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from .types import EvacuationDistrict

_JST = ZoneInfo("Asia/Tokyo")

# 🔤 HTML 実体参照の復号 (数値参照10進/16進 + 基本的な名前付き)
_NAMED_ENTITIES: dict[str, str] = {
    "amp": "&",
    "lt": "<",
    "gt": ">",
    "quot": '"',
    "apos": "'",
    "nbsp": " ",
}

_ENTITY_RE = re.compile(r"&(#x?[0-9a-fA-F]+|[a-zA-Z]+);")


def decode_html_entities(html: str) -> str:
    """HTML 実体参照を復号する (Node 版 decodeHtmlEntities 相当)。"""

    def repl(m: re.Match[str]) -> str:
        body = m.group(1)
        if body.startswith(("#x", "#X")):
            code = int(body[2:], 16)
        elif body.startswith("#"):
            code = int(body[1:], 10)
        else:
            return _NAMED_ENTITIES.get(body, m.group(0))
        try:
            return chr(code)
        except (ValueError, OverflowError):
            return m.group(0)

    return _ENTITY_RE.sub(repl, html)


_FULLWIDTH_DIGIT_RE = re.compile(r"[０-９]")


def _normalize_digits(text: str) -> str:
    """全角数字・コロンを半角へそろえる。"""
    return _FULLWIDTH_DIGIT_RE.sub(
        lambda m: chr(ord(m.group(0)) - 0xFEE0), text
    ).replace("：", ":")


def _html_to_text(fragment: str) -> str:
    """タグを取り除いてテキスト化する (<br> は改行として残す)。"""
    s = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"[ \t]+", " ", s)


_PARSE_INT10_RE = re.compile(r"^\s*([+-]?[0-9]+)")


def _parse_int10(s: str) -> int | None:
    """JavaScript の Number.parseInt(s, 10) 相当 (先行する整数部)。"""
    m = _PARSE_INT10_RE.match(s)
    return int(m.group(1)) if m else None


def _parse_count(raw: str | None) -> int | None:
    """世帯数・人数のパース。"－" や空は不明 (None)、カンマは除く。"""
    if raw is None:
        return None
    t = _normalize_digits(raw).replace(",", "").strip()
    if t == "" or t == "－" or t == "-":
        return None
    return _parse_int10(t)


def level_from_category(category: str) -> int | None:
    """区分名から警戒レベルを導出する (Node 版 levelFromCategory 相当)。

    災害対策基本法で対応が固定: 緊急安全確保=5 / 避難指示=4 /
    高齢者等避難=3。旧称の避難準備・高齢者等避難開始と避難勧告
    (2021年廃止) も読み替える。
    """
    if "緊急安全確保" in category:
        return 5
    if "避難指示" in category:
        return 4
    if "高齢者等避難" in category:
        return 3
    if "避難準備" in category:
        return 3
    if "避難勧告" in category:
        return 4
    return None


def _strip_city_prefix(district: str, city_name: str) -> str:
    """地区名の先頭に付いた市区町村名を取り除く。"""
    if city_name != "" and district.startswith(city_name) and len(district) > len(city_name):
        return district[len(city_name):]
    return district


# ------------------------------------------
# 📋 一覧ページ
# ------------------------------------------


@dataclass
class EvacListEntry:
    """一覧の1発表分 (Node 版 EvacListEntry 相当)。"""

    # 📍 市区町村名
    city_name: str
    # 📌 状態 (発令 / 解除)
    status: Literal["issued", "lifted"]
    # 🕐 発表日時 (JST 表記 "2026/11/05 08:00")
    announced_at: str
    # 📰 災害名・見出し
    headline: str
    # 🔗 詳細ページへのパス (一覧ページからの相対/絶対パス)
    detail_path: str

    def to_dict(self) -> dict:
        return {
            "cityName": self.city_name,
            "status": self.status,
            "announcedAt": self.announced_at,
            "headline": self.headline,
            "detailPath": self.detail_path,
        }


_ANNOUNCE_RE = re.compile(
    r"^((?:\[[^\]]*\]\s*|【[^】]*】\s*)*)(.+?)\s*避難情報\s*(発令|解除)\s*[:：]\s*(.*)$"
)


def _parse_announcement_text(text: str) -> tuple[str, Literal["issued", "lifted"], str] | None:
    """「<市区町村> 避難情報 {発令|解除}:<見出し>」の分解。

    市区町村名の前に [訂正] / [取消] の前置標記が付くことがある:
    - [訂正] は内容の訂正で、発表自体は有効 (同一視は標記を除いた
      市区町村名で行う)
    - [取消] はその発表の取消で、効果が反転する (発令の取消 = 発令
      が無かったことになる / 解除の取消 = 発令が続く)。複数発表の
      うち直近以外が取り消された場合までは復元できない (判断記録 10)

    戻り値は (市区町村名, 状態, 見出し)。
    """
    flat = re.sub(r"\s+", " ", _normalize_digits(text)).strip()
    m = _ANNOUNCE_RE.match(flat)
    if not m:
        return None
    cancelled = "取消" in m.group(1)
    verb_issued = m.group(3) == "発令"
    return (
        m.group(2).strip(),
        # 📌 発令×取消なし / 解除×取消あり → 発令中、それ以外は解除扱い
        "issued" if verb_issued != cancelled else "lifted",
        m.group(4).strip(),
    )


_SALESFORCE_LIST_RE = re.compile(
    r'<dl><a href="([^"]*Detail_Hinan[^"]*)"[^>]*>\s*<dt>.*?</dt>\s*<dd><p class="day">'
    r"\s*([0-9]{4}/[0-9]{2}/[0-9]{2} [0-9]{2}:[0-9]{2})\s*</p><p>([\s\S]*?)</p></dd></a>\s*</dl>"
)


def parse_salesforce_history_list(html: str) -> list[EvacListEntry]:
    """Salesforce 共通の一覧 (K_PUB_VF_HinanKankokuList) をパースする。

    群馬・千葉・神奈川・長野で共通の <dl> 形式。
    🛡️ 構造の番人 (判断記録 37): 1件も読み取れず、発表なしの目印
    (nullResult = 「避難発令情報はありません」) も無いページは形式
    変更として例外にする (Yahoo 経路と同じ作法。その県を差分対象
    から外し、発令中市区町村を誤って解除扱いにしないため)。
    """
    decoded = decode_html_entities(html)
    entries: list[EvacListEntry] = []
    for m in _SALESFORCE_LIST_RE.finditer(decoded):
        parsed = _parse_announcement_text(_html_to_text(m.group(3)))
        if not parsed:
            continue
        city_name, status, headline = parsed
        entries.append(
            EvacListEntry(
                city_name=city_name,
                status=status,
                announced_at=m.group(2),
                headline=headline,
                detail_path=m.group(1),
            )
        )
    if len(entries) == 0 and "nullResult" not in decoded:
        raise ValueError("避難情報 (Salesforce) の一覧ページの形式を認識できませんでした")
    return entries


_MIYAGI_LIST_RE = re.compile(
    r'<span class="ann_date">\s*([0-9]{4})年([0-9]{2})月([0-9]{2})日 ([0-9]{2})時([0-9]{2})分'
    r'\s*</span>\s*</p>\s*<a href="([^"]*EvaInfoDetails[^"]*)"[^>]*>([\s\S]*?)</a>'
)


def parse_miyagi_history_list(html: str) -> list[EvacListEntry]:
    """宮城県の一覧 (P_PUB_VF_HinanList) をパースする。

    発表日時は「2025年12月08日 15時52分」表記で ann_date に入り、
    状態と見出しは詳細リンクのテキストが持つ。
    🛡️ 構造の番人 (判断記録 37): 発表の断片 (ann_date / 詳細
    リンク) があるのに1件も読み取れない場合と、宮城ポータルの
    ページ自体を認識できない場合は形式変更として例外にする。
    ページの枠組みだけが認識できて発表が無い場合は正当な0件
    として扱う。
    """
    decoded = decode_html_entities(html)
    entries: list[EvacListEntry] = []
    for m in _MIYAGI_LIST_RE.finditer(decoded):
        parsed = _parse_announcement_text(_html_to_text(m.group(7)))
        if not parsed:
            continue
        city_name, status, headline = parsed
        entries.append(
            EvacListEntry(
                city_name=city_name,
                status=status,
                announced_at=f"{m.group(1)}/{m.group(2)}/{m.group(3)} {m.group(4)}:{m.group(5)}",
                headline=headline,
                detail_path=m.group(6),
            )
        )
    if len(entries) == 0:
        if "ann_date" in decoded or "EvaInfoDetails" in decoded:
            raise ValueError("避難情報 (宮城県) の一覧ページの形式を認識できませんでした")
        if "PUB_VF_PageTemplate" not in decoded and "HinanList" not in decoded:
            raise ValueError("避難情報 (宮城県) の一覧ページの形式を認識できませんでした")
    return entries


def collapse_latest_by_city(entries: list[EvacListEntry]) -> list[EvacListEntry]:
    """市区町村ごとに最新の発表だけを残す。

    一覧は新しい順だが、複数期間 (年度またぎ) を結合した場合は
    発表日時で判定する。同日時は先に現れた方 (新しい期間・
    新しい順の前方) を正とする。
    """
    by_city: dict[str, EvacListEntry] = {}
    for e in entries:
        cur = by_city.get(e.city_name)
        if cur is None or e.announced_at > cur.announced_at:
            by_city[e.city_name] = e
    return list(by_city.values())


# ------------------------------------------
# 📄 詳細ページ
# ------------------------------------------


@dataclass
class EvacDetail:
    """詳細ページのパース結果 (市区町村単位の現在状態)。"""

    # 📍 市区町村名
    city_name: str
    # 📰 災害名・見出し
    headline: str
    # 🕐 この発表の日時 (JST 表記)。読み取れない場合は None
    announced_at: str | None
    # 📋 地区別の内訳
    districts: list[EvacuationDistrict] = field(default_factory=list)
    # 👥 対象世帯数の合計。読み取れない場合は None
    total_households: int | None = None
    # 👥 対象人数の合計。読み取れない場合は None
    total_people: int | None = None

    def to_dict(self) -> dict:
        return {
            "cityName": self.city_name,
            "headline": self.headline,
            "announcedAt": self.announced_at,
            "districts": [d.to_dict() for d in self.districts],
            "totalHouseholds": self.total_households,
            "totalPeople": self.total_people,
        }


_DETAIL_A_H2_RE = re.compile(
    r"<h2>\s*([^<]*?)\s*避難情報\s*(?:発令|解除)\s*[:：]\s*(.*?)\s*"
    r"\(\s*([0-9]{4}/[0-9]{2}/[0-9]{2} [0-9]{2}:[0-9]{2})\s*発表\s*\)\s*</h2>"
)
_DETAIL_A_ROW_RE = re.compile(
    r"^(.+?)[:：](緊急安全確保|避難指示|高齢者等避難|避難準備・高齢者等避難開始|避難準備|避難勧告)"
    r"\s*(?:（?警戒レベル\s*([0-9]+)）?)?\s*(発令|解除)"
    r"\s*\(\s*([0-9]{4}/[0-9]{2}/[0-9]{2} [0-9]{2}:[0-9]{2})\s*\)"
    r"\s*対象世帯数[:：]\s*([0-9,]+|－|-)(?:世帯)?\s+対象人数[:：]\s*([0-9,]+|－|-)(?:人)?\s*$"
)
_TOTAL_HOUSEHOLDS_RE = re.compile(r"^対象世帯数\s+([0-9,]+)$")
_TOTAL_PEOPLE_RE = re.compile(r"^対象人数\s+([0-9,]+)$")


def parse_evac_detail_a(html: str) -> EvacDetail | None:
    """詳細A (群馬・千葉・神奈川の PUB_VF_Detail_Hinan 本文形式)。"""
    decoded = decode_html_entities(html)
    h2 = _DETAIL_A_H2_RE.search(decoded)
    if not h2:
        return None
    city_name = h2.group(1).strip()
    headline = h2.group(2).strip()
    announced_at = h2.group(3)
    # 📌 見出しの直後にある本文 <p> 群 (地区行が <br/> 区切りで並び、
    # 総数は後続の <p> に分かれることがある)。地区行の途中に生の
    # 改行が入ることがあるため、<br/> を区切りにしてから断片内の
    # 空白を畳んで1行化する。走査範囲は発表ブロックの直後まで
    # (フッター等の別ブロックを拾わないため)
    after_h2 = decoded[h2.end():]
    marks = [
        n
        for n in (
            after_h2.find('<span id="j_id0:PUB_VF_PageTemplate:j_id3'),
            after_h2.find('<div id="footer'),
        )
        if n >= 0
    ]
    block_end = min(marks) if marks else min(len(after_h2), 30000)
    body_blocks = re.findall(r"<p[^>]*>([\s\S]*?)</p>", after_h2[:block_end])
    if len(body_blocks) == 0:
        return EvacDetail(
            city_name=city_name,
            headline=headline,
            announced_at=announced_at,
            districts=[],
            total_households=None,
            total_people=None,
        )
    segments: list[str] = []
    for block in body_blocks:
        for seg in re.split(r"<br\s*/?>", block, flags=re.IGNORECASE):
            segments.append(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", seg)).strip())
    districts: list[EvacuationDistrict] = []
    total_households: int | None = None
    total_people: int | None = None
    # 📌 世帯数・人数が不明な行は「対象世帯数:－ 対象人数:－」と
    # 単位の接尾辞自体が省略される
    for raw_line in segments:
        line = _normalize_digits(raw_line)
        if line == "":
            continue
        total_h = _TOTAL_HOUSEHOLDS_RE.match(line)
        if total_h:
            total_households = _parse_count(total_h.group(1))
            continue
        total_p = _TOTAL_PEOPLE_RE.match(line)
        if total_p:
            total_people = _parse_count(total_p.group(1))
            continue
        m = _DETAIL_A_ROW_RE.match(line)
        if not m:
            continue
        category = m.group(2)
        explicit_level = int(m.group(3)) if m.group(3) else None
        districts.append(
            EvacuationDistrict(
                name=_strip_city_prefix(m.group(1).strip(), city_name),
                category=category,
                level=explicit_level if explicit_level is not None else level_from_category(category),
                status="lifted" if m.group(4) == "解除" else "issued",
                issued_at=m.group(5),
                households=_parse_count(m.group(6)),
                people=_parse_count(m.group(7)),
            )
        )
    return EvacDetail(
        city_name=city_name,
        headline=headline,
        announced_at=announced_at,
        districts=districts,
        total_households=total_households,
        total_people=total_people,
    )


_DETAIL_B_H3_RE = re.compile(
    r"<h3>\s*([^<]*?)\s*避難情報\s*(?:発令|解除)\s*[:：]\s*(.*?)\s*<br\s*/?>\s*"
    r"\(\s*([0-9]{4}/[0-9]{2}/[0-9]{2} [0-9]{2}:[0-9]{2})\s*発表\s*\)\s*</h3>"
)
_DETAIL_B_BLOCK_RE = re.compile(r'<dl class="table1[^"]*">([\s\S]*?)</dl>')
_DETAIL_B_DT_RE = re.compile(r"<dt[^>]*>([\s\S]*?)</dt>")
_DETAIL_B_SMALL_RE = re.compile(
    r"<span[^>]*>([^<]*?)\s+(発令|解除)\s*</span>\s*"
    r"([0-9]{4})年([0-9]{2})月([0-9]{2})日 ([0-9]{2})時([0-9]{2})分"
)


def parse_evac_detail_b(html: str) -> EvacDetail | None:
    """詳細B (宮城の P_PUB_VF_EvaInfoDetails)。

    地区ごとの <dl class="table1"> を読み、警戒レベルは区分名から
    導出する。
    """
    decoded = decode_html_entities(html)
    h3 = _DETAIL_B_H3_RE.search(decoded)
    if not h3:
        return None
    city_name = h3.group(1).strip()
    headline = h3.group(2).strip()
    announced_at = h3.group(3)
    districts: list[EvacuationDistrict] = []
    for block in _DETAIL_B_BLOCK_RE.finditer(decoded):
        inner = block.group(1)
        dt = _DETAIL_B_DT_RE.search(inner)
        if not dt:
            continue
        small = _DETAIL_B_SMALL_RE.search(dt.group(1))
        if not small:
            continue
        category = small.group(1).strip()
        # 📍 地区名は <dt> からバッジ (tag span) と <small> を除いた残り
        name_html = re.sub(
            r'<span class="tag[^"]*"[^>]*>[\s\S]*?</span>', "", dt.group(1), count=1
        )
        name_html = re.sub(r"<small>[\s\S]*?</small>", "", name_html, count=1)
        name_text = re.sub(r"\s+", " ", _html_to_text(name_html)).strip()
        dd_text = _html_to_text(inner)
        households = re.search(r"対象世帯数\s*(\S+?)世帯", dd_text)
        people = re.search(r"対象人数\s*(\S+?)人", dd_text)
        districts.append(
            EvacuationDistrict(
                name=_strip_city_prefix(name_text, city_name),
                category=category,
                level=level_from_category(category),
                status="lifted" if small.group(2) == "解除" else "issued",
                issued_at=(
                    f"{small.group(3)}/{small.group(4)}/{small.group(5)} "
                    f"{small.group(6)}:{small.group(7)}"
                ),
                households=_parse_count(households.group(1) if households else None),
                people=_parse_count(people.group(1) if people else None),
            )
        )
    totals_text = _html_to_text(decoded)
    total_h = re.search(r"総対象世帯数\s*([0-9,]+)世帯", totals_text)
    total_p = re.search(r"総対象人数\s*([0-9,]+)人", totals_text)
    return EvacDetail(
        city_name=city_name,
        headline=headline,
        announced_at=announced_at,
        districts=districts,
        total_households=_parse_count(total_h.group(1)) if total_h else None,
        total_people=_parse_count(total_p.group(1)) if total_p else None,
    )


_DETAIL_C_H2_RE = re.compile(
    r"<h2>避難情報\(([0-9]{4}/[0-9]{2}/[0-9]{2} [0-9]{2}:[0-9]{2})発表\)</h2>"
)
_DETAIL_C_TABLE_RE = re.compile(r'<table class="listViewTable">([\s\S]*?)</table>')
_DETAIL_C_ROW_RE = re.compile(r"<tr[^>]*>([\s\S]*?)</tr>")
_DETAIL_C_CELL_RE = re.compile(r"<td[^>]*>([\s\S]*?)</td>")
_DATETIME_SHAPE_RE = re.compile(r"[0-9]{4}/[0-9]{2}/[0-9]{2} [0-9]{2}:[0-9]{2}")


def parse_evac_detail_c(html: str) -> EvacDetail | None:
    """詳細C (長野の PUB_VF_Detail_Hinan 表形式)。

    地区は listViewTable の行で、世帯数セルが空のことがある。
    """
    decoded = decode_html_entities(html)
    h2 = _DETAIL_C_H2_RE.search(decoded)
    if not h2:
        return None
    announced_at = h2.group(1)
    # 📌 直後の <p> (white-space:pre-line) に「<市区町村> 避難情報
    # {発令|解除}:<見出し>」が入る
    p_start = decoded.find("<p", h2.start())
    p_end = decoded.find("</p>", p_start) if p_start >= 0 else -1
    if p_start < 0 or p_end < 0:
        return None
    p_text = _html_to_text(decoded[p_start:p_end])
    city_name = ""
    headline = ""
    for raw_line in p_text.split("\n"):
        parsed = _parse_announcement_text(raw_line)
        if parsed:
            city_name, _status, headline = parsed
            break
    if city_name == "":
        return None
    districts: list[EvacuationDistrict] = []
    table = _DETAIL_C_TABLE_RE.search(decoded)
    if table:
        for row in _DETAIL_C_ROW_RE.finditer(table.group(1)):
            cells = [
                _normalize_digits(_html_to_text(c)).strip()
                for c in _DETAIL_C_CELL_RE.findall(row.group(1))
            ]
            if len(cells) < 6:
                continue
            name, category, status_text, at, households, people = cells[:6]
            if name == "" or category == "":
                continue
            districts.append(
                EvacuationDistrict(
                    name=_strip_city_prefix(name, city_name),
                    category=category,
                    level=level_from_category(category),
                    status="lifted" if status_text == "解除" else "issued",
                    issued_at=at if _DATETIME_SHAPE_RE.fullmatch(at) else None,
                    households=_parse_count(re.sub(r"世帯$", "", households)),
                    people=_parse_count(re.sub(r"人$", "", people)),
                )
            )
    return EvacDetail(
        city_name=city_name,
        headline=headline,
        announced_at=announced_at,
        districts=districts,
        total_households=None,
        total_people=None,
    )

# ------------------------------------------
# 🗾 埼玉県 (JSON ビュー)
# ------------------------------------------


@dataclass
class SaitamaIssuance:
    """埼玉の1発表分 (地域別 JSON の EvacuationInfo の要素)。"""

    # 📍 市区町村コード6桁 (JIS 5桁 + 検査数字)
    city_code6: str
    # 📍 市区町村名 (JSON に名前があれば。無ければ None)
    city_name: str | None
    # 📌 発令区分 (発令 / 発令、一部解除 / 解除 / "")
    segment: str
    # 🕐 発令日時 (JST 表記へ正規化済み)。解釈できない場合は None
    issued_at: str | None

    def to_dict(self) -> dict:
        return {
            "cityCode6": self.city_code6,
            "cityName": self.city_name,
            "segment": self.segment,
            "issuedAt": self.issued_at,
        }


_SAITAMA_SLASH_RE = re.compile(r"^([0-9]{4})/([0-9]{2})/([0-9]{2})[ T]([0-9]{2}):([0-9]{2})")
_SAITAMA_JP_RE = re.compile(r"^([0-9]{4})年([0-9]{2})月([0-9]{2})日\s*([0-9]{2})時([0-9]{2})分")


def _parse_iso8601(t: str) -> datetime | None:
    """ISO 8601 表記だけを受ける (Date.parse の旧来表記は受けない)。

    タイムゾーンの無い表記は JST として解釈する (Node 版は実行
    環境のタイムゾーン依存になる箇所。表現差として明記)。
    """
    s = t[:-1] + "+00:00" if t.endswith(("Z", "z")) else t
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_JST)
    return dt


def normalize_saitama_datetime(raw: str) -> str | None:
    """埼玉 JSON の日時表記を JST 表記へ正規化する。

    area.js は文字列比較しかしないため実表記は未確認で、想定
    される表記 (YYYY/MM/DD HH:MM / ISO 8601 / 年月日表記) を
    すべて受ける。
    """
    t = _normalize_digits(raw).strip()
    m = _SAITAMA_SLASH_RE.match(t) or _SAITAMA_JP_RE.match(t)
    if m:
        return f"{m.group(1)}/{m.group(2)}/{m.group(3)} {m.group(4)}:{m.group(5)}"
    parsed = _parse_iso8601(t)
    if parsed is not None:
        jst = parsed.astimezone(_JST)
        return (
            f"{jst.year:04d}/{jst.month:02d}/{jst.day:02d} "
            f"{jst.hour:02d}:{jst.minute:02d}"
        )
    return None


def parse_saitama_area_json(text: str) -> list[SaitamaIssuance]:
    """埼玉の地域別 JSON をパースする。

    発令が無いときは {} で、EvacuationInfo が無い/空なら空リスト
    を返す。JSON として壊れている場合は例外にする (取得失敗
    として扱わせるため)。
    🛡️ 構造の番人 (判断記録 37): EvacuationInfo が配列でない
    場合と、空オブジェクトでも EvacuationInfo でもない応答
    (エラー応答など) は形式変更として例外にする。正当な0件は
    {} の形でのみ生じる。
    """
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("避難情報 (埼玉県) の JSON の形式を認識できませんでした")
    if "EvacuationInfo" not in data:
        if len(data) > 0:
            raise ValueError(
                "避難情報 (埼玉県) の JSON に EvacuationInfo がありません (形式変更の疑い)"
            )
        return []
    lst = data["EvacuationInfo"]
    if not isinstance(lst, list):
        raise ValueError(
            "避難情報 (埼玉県) の JSON の EvacuationInfo が配列ではありません (形式変更の疑い)"
        )
    out: list[SaitamaIssuance] = []
    for item in lst:
        rec = item if isinstance(item, dict) else {}
        issue_info = rec.get("IssueInfo")
        issue_info = issue_info if isinstance(issue_info, dict) else {}
        municipality = issue_info.get("municipality")
        municipality = municipality if isinstance(municipality, dict) else {}
        process = rec.get("process")
        process = process if isinstance(process, dict) else {}
        code = municipality.get("code")
        code = code if isinstance(code, str) else ""
        if code == "":
            continue
        name = municipality.get("name")
        segment = process.get("segment")
        issued_raw = process.get("IssueDatetime")
        out.append(
            SaitamaIssuance(
                city_code6=code,
                city_name=name if isinstance(name, str) else None,
                segment=segment if isinstance(segment, str) else "",
                issued_at=(
                    normalize_saitama_datetime(issued_raw)
                    if isinstance(issued_raw, str)
                    else None
                ),
            )
        )
    return out


# ------------------------------------------
# 🌐 Yahoo!天気・災害 (第3期の非公式フォールバック)
# ------------------------------------------
# 📌 公式ポータル未対応県の受け皿として Yahoo!天気・災害の県別
# ページ (https://crisis.yahoo.co.jp/evacuation/<県コード>/) を
# 読む (判断記録 12)。形式の詳細は Node 版 convert.ts の同節の
# コメントが正。要点: 一覧に載るのは避難情報だけではなく、
# 「避難所開設」は発令ではないため、警戒レベルの区分名のバッジ
# を持つ要素だけを発令として扱う。県別ページに載るのは市区
# 町村名・バッジだけで、発令日時・対象地区・災害名は載らない
# ため、Yahoo 経由のイベントは announced_at: None /
# districts: [] / headline: "" になる。


@dataclass
class YahooEvacEntry:
    """Yahoo 県別ページの1市区町村分 (Node 版 YahooEvacEntry 相当)。"""

    # 📍 市区町村名 (例 "島本町")
    city_name: str
    # 🏷️ ページが表示していたバッジ表記すべて (避難所開設を含む)
    badges: list[str] = field(default_factory=list)
    # ⚠️ 発令バッジから導出した最大警戒レベル。発令バッジが
    # 無ければ None (= 避難の発令ではない)
    max_level: int | None = None

    def to_dict(self) -> dict:
        return {
            "cityName": self.city_name,
            "badges": list(self.badges),
            "maxLevel": self.max_level,
        }


_YAHOO_ANCHOR_RE = re.compile(r'<a href="/evacuation/[0-9]{2}/[0-9]{5}/"[^>]*>([\s\S]*?)</a>')
_YAHOO_AREA_RE = re.compile(r'<span class="area">([^<]+)</span>')
_YAHOO_BADGE_RE = re.compile(r"<span[^>]*>([^<>]+)</span>")


def parse_yahoo_evacuation_list(html: str) -> list[YahooEvacEntry]:
    """Yahoo!天気・災害の県別ページをパースする。

    空状態と一覧のどちらの目印も無いページ (形式変更・エラー
    応答など) は例外にする (取得失敗として扱い、その県を差分
    対象から外すため)。一覧セクションがあるのに市区町村リンク
    が1件も読み取れない場合も同様に例外にする (形式変更を
    「全解除」と誤認しないため)。
    """
    decoded = decode_html_entities(html)
    has_list = 'id="citylist"' in decoded
    has_empty_marker = "現在、避難情報はありません" in decoded
    if not has_list and not has_empty_marker:
        raise ValueError("Yahoo!天気・災害の避難情報ページの形式を認識できませんでした")
    if not has_list:
        return []
    by_city: dict[str, YahooEvacEntry] = {}
    anchors = 0
    for m in _YAHOO_ANCHOR_RE.finditer(decoded):
        inner = m.group(1)
        area = _YAHOO_AREA_RE.search(inner)
        if not area:
            continue
        anchors += 1
        city_name = area.group(1).strip()
        # 🏷️ バッジは入れ子の <span> の最内テキスト。一覧要素内の
        # span テキストから市区町村名自身を除いた残りがバッジ表記
        badges: list[str] = []
        for b in _YAHOO_BADGE_RE.finditer(inner):
            label = b.group(1).strip()
            if label != "" and label != city_name and label not in badges:
                badges.append(label)
        levels = [lv for lv in (level_from_category(b) for b in badges) if lv is not None]
        max_level = max(levels) if levels else None
        cur = by_city.get(city_name)
        if cur is None:
            by_city[city_name] = YahooEvacEntry(
                city_name=city_name, badges=badges, max_level=max_level
            )
        else:
            # 📌 同一市区町村が複数行に現れた場合は高い方のレベルを採る
            if cur.max_level is None:
                cur.max_level = max_level
            elif max_level is not None:
                cur.max_level = max(cur.max_level, max_level)
            for b in badges:
                if b not in cur.badges:
                    cur.badges.append(b)
    if anchors == 0:
        raise ValueError(
            "Yahoo!天気・災害の避難情報ページから市区町村リンクを読み取れませんでした"
        )
    return list(by_city.values())
