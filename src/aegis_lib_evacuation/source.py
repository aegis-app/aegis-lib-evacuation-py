"""避難情報 (都道府県防災ポータル) の取り込み (Python 版)。

Node 版 aegis-lib-evacuation の source.ts の移植。避難情報は
市区町村長が発令し、気象庁防災情報XML には含まれない。Lアラー
ト (FMMC) は承認制で公開 API が無いため、第1期は公式の都道
府県防災ポータルから現在状態を取得する (判断記録 10)。第3期は
公式未対応県の受け皿として Yahoo!天気・災害も巡回する (非公式
フォールバック、判断記録 12)。変換は convert が担い、本
モジュールは巡回だけを行う。

📌 ポータルは「現在の状態」しか出さない電文ストリームでは
ないため、作法は有効集合型 (warning / heat と同じ):
- 県ごとに一覧を取得し、市区町村ごとの最新発表だけを残す
- 最新発表が発令の市区町村は詳細ページを取り、地区別内訳を
  付ける (詳細は発表単位でキャッシュし、同じ発表を取り直さない)
- 一覧の取得に失敗した県は fetched_scopes から外し、前回状態を
  保持する (障害で全解除に見せないため)。詳細の取得に失敗した
  場合はキャッシュ済みの詳細か、一覧だけの情報で下書きを作る
- 発令一覧から消えた市区町村の解除化はハブのストア側が担う

📌 Node 版との表現差: Node 版は Yahoo 巡回を同時実行数4の
プールで回し、drafts / fetched_scopes の並びは完了順で不定。
本移植もスレッドプールで回すが、結果は対象県の順序で決定的に
返す (集合としては同一)。fetch_evacuation_snapshots は Node 版
が公式・Yahoo を並行に取るのに対し、本移植は順に取る。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Literal
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from aegis_lib_core import describe_error, log_warn
from aegis_lib_core import fetch_text as _core_fetch_text

from .convert import (
    EvacDetail,
    EvacListEntry,
    collapse_latest_by_city,
    parse_evac_detail_a,
    parse_evac_detail_b,
    parse_evac_detail_c,
    parse_miyagi_history_list,
    parse_saitama_area_json,
    parse_salesforce_history_list,
    parse_yahoo_evacuation_list,
)
from .types import EvacuationDraft

_JST = ZoneInfo("Asia/Tokyo")

FetchText = Callable[[str], str]


def _fetch_text_default(url: str) -> str:
    """共有基盤 (aegis-lib-core) の fetch_text を使う。

    User-Agent + 15秒タイムアウト。HTTP エラーの文面
    (「防災ポータルが <status> を返しました (<url>)」) は
    Node 版の既定取得と同一。
    📌 Node 版は UTF-8 として復号できないバイト列を置換文字に
    する (TextDecoder の既定) が、core の fetch_text は厳密な
    復号で例外にする。実ページは正常な UTF-8 のため実害はない。
    """
    return _core_fetch_text(url, label="防災ポータル")


@dataclass
class EvacPrefectureConfig:
    """対象県の設定 (Node 版 EvacPrefectureConfig 相当)。"""

    # 🔖 識別子 (ログ・キャッシュキー用)
    slug: str
    # 📍 都道府県コード (JIS X 0401 の2桁)
    pref_code: str
    # 📍 都道府県名
    pref_name: str
    # 🌐 ポータルのベース URL
    base_url: str
    # 📋 一覧の形式
    list_kind: Literal["salesforce-history", "miyagi-history", "saitama-json"]
    # 📄 詳細ページの形式 (convert の各パーサに対応)
    detail_kind: Literal["A", "B", "C"] | None

    def to_dict(self) -> dict:
        return {
            "slug": self.slug,
            "prefCode": self.pref_code,
            "prefName": self.pref_name,
            "baseUrl": self.base_url,
            "listKind": self.list_kind,
            "detailKind": self.detail_kind,
        }


@dataclass
class Prefecture:
    """都道府県のコードと名前 (Yahoo 巡回の対象県など)。"""

    pref_code: str
    pref_name: str

    def to_dict(self) -> dict:
        return {"prefCode": self.pref_code, "prefName": self.pref_name}


# 🗾 第1期の対象県 (公式ポータルで機械可読な現在状態が取れる県)
EVAC_PREFECTURES: tuple[EvacPrefectureConfig, ...] = (
    EvacPrefectureConfig(
        slug="gunma",
        pref_code="10",
        pref_name="群馬県",
        base_url="https://pref-gunma-bousai.my.salesforce-sites.com",
        list_kind="salesforce-history",
        detail_kind="A",
    ),
    EvacPrefectureConfig(
        slug="saitama",
        pref_code="11",
        pref_name="埼玉県",
        base_url="https://www.pref.saitama.lg.jp",
        list_kind="saitama-json",
        detail_kind=None,
    ),
    EvacPrefectureConfig(
        slug="miyagi",
        pref_code="04",
        pref_name="宮城県",
        base_url="https://miyagi-bousai.my.salesforce-sites.com",
        list_kind="miyagi-history",
        detail_kind="B",
    ),
    EvacPrefectureConfig(
        slug="chiba",
        pref_code="12",
        pref_name="千葉県",
        base_url="https://www.bousai.pref.chiba.lg.jp",
        list_kind="salesforce-history",
        detail_kind="A",
    ),
    EvacPrefectureConfig(
        slug="kanagawa",
        pref_code="14",
        pref_name="神奈川県",
        base_url="https://www.bousai.pref.kanagawa.jp",
        list_kind="salesforce-history",
        detail_kind="A",
    ),
    EvacPrefectureConfig(
        slug="nagano",
        pref_code="20",
        pref_name="長野県",
        base_url="https://nagano-pref-bousai.my.salesforce-sites.com",
        list_kind="salesforce-history",
        detail_kind="C",
    ),
)

# 🗾 埼玉の地域別 JSON の地域キー (県ポータルの area.js が定義する
# 10地域。ファイル名は evacuation_<地域>_area.json)
_SAITAMA_AREAS: tuple[str, ...] = (
    "saitama",
    "nanbu",
    "nanseibu",
    "tobu",
    "kenou",
    "kawagoehiki",
    "seibu",
    "tone",
    "hokubu",
    "chichibu",
)

# 🗾 埼玉の市区町村コード (6桁) → 市区町村名。県ポータルの
# 避難情報欄が持つ全63市区町村の一覧 (2026-11-30 取得) から起こした
# 対応表で、JSON ビューが名前を返さない場合の補完に使う
_SAITAMA_CITY_NAMES: dict[str, str] = {
    "111007": "さいたま市",
    "112011": "川越市",
    "112020": "熊谷市",
    "112038": "川口市",
    "112062": "行田市",
    "112071": "秩父市",
    "112089": "所沢市",
    "112097": "飯能市",
    "112101": "加須市",
    "112119": "本庄市",
    "112127": "東松山市",
    "112143": "春日部市",
    "112151": "狭山市",
    "112160": "羽生市",
    "112178": "鴻巣市",
    "112186": "深谷市",
    "112194": "上尾市",
    "112216": "草加市",
    "112224": "越谷市",
    "112232": "蕨市",
    "112241": "戸田市",
    "112259": "入間市",
    "112275": "朝霞市",
    "112283": "志木市",
    "112291": "和光市",
    "112305": "新座市",
    "112313": "桶川市",
    "112321": "久喜市",
    "112330": "北本市",
    "112348": "八潮市",
    "112356": "富士見市",
    "112372": "三郷市",
    "112381": "蓮田市",
    "112399": "坂戸市",
    "112402": "幸手市",
    "112411": "鶴ヶ島市",
    "112429": "日高市",
    "112437": "吉川市",
    "112453": "ふじみ野市",
    "112461": "白岡市",
    "113018": "伊奈町",
    "113247": "三芳町",
    "113263": "毛呂山町",
    "113271": "越生町",
    "113417": "滑川町",
    "113425": "嵐山町",
    "113433": "小川町",
    "113468": "川島町",
    "113476": "吉見町",
    "113484": "鳩山町",
    "113492": "ときがわ町",
    "113611": "横瀬町",
    "113620": "皆野町",
    "113638": "長瀞町",
    "113654": "小鹿野町",
    "113697": "東秩父村",
    "113816": "美里町",
    "113832": "神川町",
    "113859": "上里町",
    "114081": "寄居町",
    "114421": "宮代町",
    "114642": "杉戸町",
    "114651": "松伏町",
}


@dataclass
class EvacSnapshot:
    """避難情報スナップショット (下書き + 取得に成功した県スコープ)。"""

    drafts: list[EvacuationDraft] = field(default_factory=list)
    # 📍 取得に成功した都道府県コード。ここに無い県は差分対象外
    fetched_scopes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "drafts": [d.to_dict() for d in self.drafts],
            "fetchedScopes": list(self.fetched_scopes),
        }


def _jst_year_month(now: datetime) -> tuple[int, int]:
    """JST の年月 (期間またぎ判定用)。naive な datetime は UTC として扱う。"""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    jst = now.astimezone(_JST)
    return jst.year, jst.month


def salesforce_list_years(now: datetime) -> list[int]:
    """Salesforce 一覧の対象年度 (年度 = 4月始まり)。

    年度が切り替わった直後の4月は、前年度の一覧も併せて取る
    (3月末の発令が年度一覧から消えて誤って解除扱いになるのを防ぐ)。
    """
    year, month = _jst_year_month(now)
    fy = year - 1 if month < 4 else year
    return [fy, fy - 1] if month == 4 else [fy]


def miyagi_list_years(now: datetime) -> list[int]:
    """宮城一覧の対象暦年。年が切り替わった直後の1月は前年も併せて取る。"""
    year, month = _jst_year_month(now)
    return [year, year - 1] if month == 1 else [year]


class EvacuationSource:
    """避難情報ソース。詳細ページのキャッシュ (発表単位) を保持する。"""

    def __init__(
        self,
        fetch_text: FetchText | None = None,
        prefectures: tuple[EvacPrefectureConfig, ...] | list[EvacPrefectureConfig] | None = None,
        now: Callable[[], datetime] | None = None,
    ):
        self._fetch_text: FetchText = fetch_text if fetch_text is not None else _fetch_text_default
        self._prefectures = prefectures if prefectures is not None else EVAC_PREFECTURES
        self._now: Callable[[], datetime] = (
            now if now is not None else (lambda: datetime.now(timezone.utc))
        )
        # 🗂️ 詳細ページのキャッシュ (キー: 県 slug + 詳細パス)
        self._detail_cache: dict[str, EvacDetail] = {}

    def fetch_snapshot(self) -> EvacSnapshot:
        """全県を巡回してスナップショットを作る。

        県単位の失敗は fetched_scopes から外すだけで、例外には
        しない。
        """
        drafts: list[EvacuationDraft] = []
        fetched_scopes: list[str] = []
        for pref in self._prefectures:
            try:
                pref_drafts = (
                    self._fetch_saitama(pref)
                    if pref.list_kind == "saitama-json"
                    else self._fetch_salesforce_pref(pref)
                )
                drafts.extend(pref_drafts)
                fetched_scopes.append(pref.pref_code)
            except Exception as err:  # noqa: BLE001 (県単位で切り分ける作法が正)
                log_warn(
                    f"避難情報 ({pref.pref_name}) の取得に失敗しました。"
                    f"前回状態を保持します: {describe_error(err)}",
                    "evacuation",
                )
        return EvacSnapshot(drafts=drafts, fetched_scopes=fetched_scopes)

    def _fetch_salesforce_pref(self, pref: EvacPrefectureConfig) -> list[EvacuationDraft]:
        """Salesforce 系 (群馬・千葉・神奈川・長野・宮城) の1県分。"""
        now = self._now()
        entries: list[EvacListEntry] = []
        if pref.list_kind == "miyagi-history":
            for year in miyagi_list_years(now):
                url = f"{pref.base_url}/P_PUB_VF_HinanList?searchyear={year}&kind=hinankankoku"
                entries.extend(parse_miyagi_history_list(self._fetch_text(url)))
        else:
            for fy in salesforce_list_years(now):
                url = f"{pref.base_url}/K_PUB_VF_HinanKankokuList?searchyear={fy}"
                entries.extend(parse_salesforce_history_list(self._fetch_text(url)))
        drafts: list[EvacuationDraft] = []
        for entry in collapse_latest_by_city(entries):
            if entry.status != "issued":
                continue  # 最新が解除なら発令なし
            drafts.append(self._build_draft(pref, entry))
        return drafts

    def _build_draft(self, pref: EvacPrefectureConfig, entry: EvacListEntry) -> EvacuationDraft:
        """発令中の1市区町村分の下書きを作る。

        詳細ページは発表単位でキャッシュし、取得に失敗したら
        キャッシュか一覧情報だけで作る。
        """
        detail_url = urljoin(pref.base_url, entry.detail_path)
        cache_key = f"{pref.slug}:{entry.detail_path}"
        detail = self._detail_cache.get(cache_key)
        if detail is None and pref.detail_kind is not None:
            try:
                html = self._fetch_text(detail_url)
                if pref.detail_kind == "A":
                    detail = parse_evac_detail_a(html)
                elif pref.detail_kind == "B":
                    detail = parse_evac_detail_b(html)
                else:
                    detail = parse_evac_detail_c(html)
                if detail is not None:
                    self._detail_cache[cache_key] = detail
            except Exception:  # noqa: BLE001 (詳細が取れなくても発令自体は一覧で確定している)
                # 📌 詳細が取れなくても市区町村の発令自体は一覧で
                # 確定しているため、一覧情報だけの下書きに倒す
                # (解除にはしない)
                detail = None
        districts = detail.districts if detail is not None else []
        issued_levels = [
            d.level for d in districts if d.status == "issued" and d.level is not None
        ]
        announced_at = (
            detail.announced_at
            if detail is not None and detail.announced_at is not None
            else entry.announced_at
        )
        return EvacuationDraft(
            kind="evacuation",
            key=f"evacuation:{pref.pref_code}:{entry.city_name}",
            pref_code=pref.pref_code,
            pref_name=pref.pref_name,
            city_code="",
            city_name=entry.city_name,
            status="issued",
            max_level=max(issued_levels) if issued_levels else None,
            headline=(detail.headline or entry.headline) if detail is not None else entry.headline,
            announced_at=announced_at,
            time=announced_at,
            districts=districts,
            total_households=detail.total_households if detail is not None else None,
            total_people=detail.total_people if detail is not None else None,
            official=True,
            source_url=detail_url,
        )

    def _fetch_saitama(self, pref: EvacPrefectureConfig) -> list[EvacuationDraft]:
        """埼玉県分。

        地域別 JSON を全て取得できた場合だけ県として成立させる
        (一部地域の失敗で、その地域の発令中市区町村を誤って解除
        扱いにしないため)。
        """
        # 📍 市区町村コード6桁 → 最新の発表 (地域をまたいで集約する)
        latest_by_city: dict[str, dict] = {}
        for area in _SAITAMA_AREAS:
            url = f"{pref.base_url}/json-files/bousai_view/evacuation_{area}_area.json"
            issuances = parse_saitama_area_json(self._fetch_text(url))
            for iss in issuances:
                cur = latest_by_city.get(iss.city_code6)
                if cur is None or (iss.issued_at or "") >= (cur["issued_at"] or ""):
                    latest_by_city[iss.city_code6] = {
                        "segment": iss.segment,
                        "issued_at": iss.issued_at,
                        "city_name": iss.city_name,
                    }
        drafts: list[EvacuationDraft] = []
        for code6, latest in latest_by_city.items():
            # 📌 最新の区分が発令系 (発令 / 発令、一部解除) の市区
            # 町村だけが発令中。解除が最新なら発令なし
            if latest["segment"] != "発令" and latest["segment"] != "発令、一部解除":
                continue
            city_code = code6[:5]
            city_name = latest["city_name"]
            if city_name is None:
                city_name = _SAITAMA_CITY_NAMES.get(code6, code6)
            drafts.append(
                EvacuationDraft(
                    kind="evacuation",
                    key=f"evacuation:{pref.pref_code}:{city_code}",
                    pref_code=pref.pref_code,
                    pref_name=pref.pref_name,
                    city_code=city_code,
                    city_name=city_name,
                    status="issued",
                    # 📌 JSON ビューには警戒レベル・地区別内訳が含まれない
                    max_level=None,
                    headline="",
                    announced_at=latest["issued_at"],
                    time=latest["issued_at"] or "",
                    districts=[],
                    total_households=None,
                    total_people=None,
                    official=True,
                    # 🔗 JSON ビュー自体は表示用データのため、参照先は
                    # 県ポータルの避難情報一覧 (トップの避難情報欄) を指す
                    source_url=f"{pref.base_url}/theme/anzen/index.html",
                )
            )
        return drafts


# ------------------------------------------
# 🌐 Yahoo!天気・災害 (第3期の非公式フォールバック)
# ------------------------------------------

# 🗾 全都道府県 (JIS X 0401 のコード順)
ALL_PREFECTURES: tuple[Prefecture, ...] = (
    Prefecture("01", "北海道"),
    Prefecture("02", "青森県"),
    Prefecture("03", "岩手県"),
    Prefecture("04", "宮城県"),
    Prefecture("05", "秋田県"),
    Prefecture("06", "山形県"),
    Prefecture("07", "福島県"),
    Prefecture("08", "茨城県"),
    Prefecture("09", "栃木県"),
    Prefecture("10", "群馬県"),
    Prefecture("11", "埼玉県"),
    Prefecture("12", "千葉県"),
    Prefecture("13", "東京都"),
    Prefecture("14", "神奈川県"),
    Prefecture("15", "新潟県"),
    Prefecture("16", "富山県"),
    Prefecture("17", "石川県"),
    Prefecture("18", "福井県"),
    Prefecture("19", "山梨県"),
    Prefecture("20", "長野県"),
    Prefecture("21", "岐阜県"),
    Prefecture("22", "静岡県"),
    Prefecture("23", "愛知県"),
    Prefecture("24", "三重県"),
    Prefecture("25", "滋賀県"),
    Prefecture("26", "京都府"),
    Prefecture("27", "大阪府"),
    Prefecture("28", "兵庫県"),
    Prefecture("29", "奈良県"),
    Prefecture("30", "和歌山県"),
    Prefecture("31", "鳥取県"),
    Prefecture("32", "島根県"),
    Prefecture("33", "岡山県"),
    Prefecture("34", "広島県"),
    Prefecture("35", "山口県"),
    Prefecture("36", "徳島県"),
    Prefecture("37", "香川県"),
    Prefecture("38", "愛媛県"),
    Prefecture("39", "高知県"),
    Prefecture("40", "福岡県"),
    Prefecture("41", "佐賀県"),
    Prefecture("42", "長崎県"),
    Prefecture("43", "熊本県"),
    Prefecture("44", "大分県"),
    Prefecture("45", "宮崎県"),
    Prefecture("46", "鹿児島県"),
    Prefecture("47", "沖縄県"),
)

# 🚫 Yahoo フォールバックから除外する県 = 公式ポータル対応県。
# 除外の定義はここ一箇所だけに置き、EVAC_PREFECTURES (公式側の
# 対応表) から導出する。公式対応県が増えたら EVAC_PREFECTURES に
# 足すだけで Yahoo 側の対象からも自動で外れる (判断記録 12)
YAHOO_EVAC_EXCLUDED_PREF_CODES: tuple[str, ...] = tuple(p.pref_code for p in EVAC_PREFECTURES)

# 🌐 Yahoo フォールバックの対象県 (公式未対応の都道府県)
YAHOO_EVAC_PREFECTURES: tuple[Prefecture, ...] = tuple(
    p for p in ALL_PREFECTURES if p.pref_code not in YAHOO_EVAC_EXCLUDED_PREF_CODES
)


def yahoo_evacuation_url(pref_code: str) -> str:
    """Yahoo!天気・災害の県別ページ URL。"""
    return f"https://crisis.yahoo.co.jp/evacuation/{pref_code}/"


# 🌐 Yahoo 巡回の同時実行数。41県分を直列に引くと遅延が積み上がる
# ため小さなプールで回す (先方負荷を考え控えめな数にする)
_YAHOO_CONCURRENCY = 4


class YahooEvacuationSource:
    """Yahoo!天気・災害ソース。

    県別ページの一覧だけを読み、発令バッジ (警戒レベルの区分名)
    を持つ市区町村を下書きにする。避難所開設だけの市区町村は
    発令ではないため下書きにしない。県単位の失敗 (取得失敗・
    形式認識失敗) は公式側と同様に fetched_scopes から外し、
    前回状態を保持する。
    """

    def __init__(
        self,
        fetch_text: FetchText | None = None,
        prefectures: tuple[Prefecture, ...] | list[Prefecture] | None = None,
    ):
        self._fetch_text: FetchText = fetch_text if fetch_text is not None else _fetch_text_default
        self._prefectures = prefectures if prefectures is not None else YAHOO_EVAC_PREFECTURES

    def fetch_snapshot(self) -> EvacSnapshot:
        """全対象県を巡回してスナップショットを作る。"""

        def work(pref: Prefecture) -> tuple[list[EvacuationDraft], str | None]:
            try:
                entries = parse_yahoo_evacuation_list(
                    self._fetch_text(yahoo_evacuation_url(pref.pref_code))
                )
                drafts: list[EvacuationDraft] = []
                for entry in entries:
                    # 📌 避難所開設のみの市区町村は発令ではない
                    if entry.max_level is None:
                        continue
                    drafts.append(
                        EvacuationDraft(
                            kind="evacuation",
                            key=f"evacuation:{pref.pref_code}:{entry.city_name}",
                            pref_code=pref.pref_code,
                            pref_name=pref.pref_name,
                            city_code="",
                            city_name=entry.city_name,
                            status="issued",
                            max_level=entry.max_level,
                            # 📌 県別ページには災害名・発令日時・地区内訳は載らない
                            headline="",
                            announced_at=None,
                            time="",
                            districts=[],
                            total_households=None,
                            total_people=None,
                            official=False,
                            source_url=yahoo_evacuation_url(pref.pref_code),
                        )
                    )
                return drafts, pref.pref_code
            except Exception as err:  # noqa: BLE001 (県単位で切り分ける作法が正)
                log_warn(
                    f"避難情報 (Yahoo: {pref.pref_name}) の取得に失敗しました。"
                    f"前回状態を保持します: {describe_error(err)}",
                    "evacuation",
                )
                return [], None

        drafts: list[EvacuationDraft] = []
        fetched_scopes: list[str] = []
        workers = max(1, min(_YAHOO_CONCURRENCY, len(self._prefectures)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            # 📌 map は入力順に結果を返すため、並びは対象県の順序で決定的
            for pref_drafts, scope in pool.map(work, self._prefectures):
                drafts.extend(pref_drafts)
                if scope is not None:
                    fetched_scopes.append(scope)
        return EvacSnapshot(drafts=drafts, fetched_scopes=fetched_scopes)


@dataclass
class EvacuationSnapshots:
    """避難情報の取得結果一式 (公式ポータル分 + Yahoo 分)。

    経路ごとにハブのストアへの適用時の SourceId が違うため
    分けて保持する。
    """

    portal: EvacSnapshot
    yahoo: EvacSnapshot

    def to_dict(self) -> dict:
        return {"portal": self.portal.to_dict(), "yahoo": self.yahoo.to_dict()}


# 📸 共有インスタンス経由の取得 (Node 版 fetchEvacuationSnapshots 相当)
_shared_source: EvacuationSource | None = None
_shared_yahoo_source: YahooEvacuationSource | None = None


def fetch_evacuation_snapshots() -> EvacuationSnapshots:
    """共有インスタンスで公式ポータル分 + Yahoo 分を取得する。"""
    global _shared_source, _shared_yahoo_source
    if _shared_source is None:
        _shared_source = EvacuationSource()
    if _shared_yahoo_source is None:
        _shared_yahoo_source = YahooEvacuationSource()
    portal = _shared_source.fetch_snapshot()
    yahoo = _shared_yahoo_source.fetch_snapshot()
    return EvacuationSnapshots(portal=portal, yahoo=yahoo)
