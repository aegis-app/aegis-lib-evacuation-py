"""aegis-lib-evacuation (Python 版): 避難情報の取り込みライブラリ。

Node 版 aegis-lib-evacuation の Python 移植。都道府県防災
ポータル (公式) と Yahoo!天気・災害 (公式未対応県の非公式
フォールバック) から避難情報の現在状態を取り込む。公開 API は
Node 版の index.ts (types / convert / source の全公開) と
揃え、同一フィクスチャに対する出力の一致を契約テストで固定
している。
"""

from .convert import (
    EvacDetail,
    EvacListEntry,
    SaitamaIssuance,
    YahooEvacEntry,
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
from .source import (
    ALL_PREFECTURES,
    EVAC_PREFECTURES,
    YAHOO_EVAC_EXCLUDED_PREF_CODES,
    YAHOO_EVAC_PREFECTURES,
    EvacPrefectureConfig,
    EvacSnapshot,
    EvacuationSnapshots,
    EvacuationSource,
    Prefecture,
    YahooEvacuationSource,
    fetch_evacuation_snapshots,
    miyagi_list_years,
    salesforce_list_years,
    yahoo_evacuation_url,
)
from .types import EvacuationDistrict, EvacuationDraft, EvacuationEvent

__all__ = [
    "ALL_PREFECTURES",
    "EVAC_PREFECTURES",
    "YAHOO_EVAC_EXCLUDED_PREF_CODES",
    "YAHOO_EVAC_PREFECTURES",
    "EvacDetail",
    "EvacListEntry",
    "EvacPrefectureConfig",
    "EvacSnapshot",
    "EvacuationDistrict",
    "EvacuationDraft",
    "EvacuationEvent",
    "EvacuationSnapshots",
    "EvacuationSource",
    "Prefecture",
    "SaitamaIssuance",
    "YahooEvacEntry",
    "YahooEvacuationSource",
    "collapse_latest_by_city",
    "decode_html_entities",
    "fetch_evacuation_snapshots",
    "level_from_category",
    "miyagi_list_years",
    "normalize_saitama_datetime",
    "parse_evac_detail_a",
    "parse_evac_detail_b",
    "parse_evac_detail_c",
    "parse_miyagi_history_list",
    "parse_saitama_area_json",
    "parse_salesforce_history_list",
    "parse_yahoo_evacuation_list",
    "salesforce_list_years",
    "yahoo_evacuation_url",
]

__version__ = "0.1.0"
