# aegis-lib-evacuation (Python 版)

避難情報 (都道府県防災ポータル + Yahoo!天気・災害フォールバック)
の取り込みライブラリの Python 版。Node 版 `aegis-lib-evacuation`
の移植で、外部の開発者が自分のプログラムへ解析処理を組み込める
よう、両言語で同じ挙動を提供する (二言語方針は `https://github.com/aegis-app/aegis-lib-core/blob/main/SPLIT-PLAN.md`
参照)。

- 変換 (`convert`): 公式ポータルの一覧 (Salesforce 共通基盤 /
  宮城県)・詳細 (本文形式 / dl 形式 / 表形式)・埼玉県の地域別
  JSON・Yahoo!天気・災害の県別ページの構造化解釈
- 巡回 (`source`): `EvacuationSource` (公式ポータル6県) と
  `YahooEvacuationSource` (公式未対応41県) が市区町村ごとの
  下書き (EvacuationDraft) と、健全に取得できた県の集合
  (fetched_scopes) を返す。取得に失敗した県・形式を認識できない
  県は fetched_scopes から外す (障害や形式変更を「全解除」と
  誤認しない)
- 🛡️ 構造の番人 (判断記録 37): 一覧・JSON の形式を認識できない
  応答は変換器が例外 (ValueError) にする。「成功・0件」に倒して
  発令中の市区町村を誤って解除扱いにすることはない
- 型 (`types`): `EvacuationEvent` / `EvacuationDraft` /
  `EvacuationDistrict` (dataclass。属性は snake_case、`to_dict()`
  が Node 版と同一の camelCase 辞書を返す)

依存: `aegis-lib-core` (Python 版。ログ・エラー展開・取得)、
Python 標準ライブラリのみ (Python 3.11+)

## 使い方 (Python)

```python
from aegis_lib_evacuation import EvacuationSource, YahooEvacuationSource

portal = EvacuationSource().fetch_snapshot()
yahoo = YahooEvacuationSource().fetch_snapshot()
for draft in portal.drafts + yahoo.drafts:
    print(draft.pref_name, draft.city_name, draft.max_level)
```

変換だけを使う場合 (取得は自前で行う組み込み):

```python
from aegis_lib_evacuation import parse_salesforce_history_list, collapse_latest_by_city

entries = collapse_latest_by_city(parse_salesforce_history_list(html_text))
for entry in entries:
    if entry.status == "issued":
        print(entry.city_name, entry.headline)
```

## 使い方 (Node 版・参考)

```ts
import { EvacuationSource, YahooEvacuationSource } from "aegis-lib-evacuation";

const portal = await new EvacuationSource().fetchSnapshot();
const yahoo = await new YahooEvacuationSource().fetchSnapshot();
for (const draft of [...portal.drafts, ...yahoo.drafts]) {
  console.log(draft.prefName, draft.cityName, draft.maxLevel);
}
```

## Node 版との契約 (言語間契約テスト)

- フィクスチャ (実ポータルの HTML / JSON 抜粋) は Node 版と
  同一のものを同梱する
- `tests/fixtures/expected/` は Node 版の変換器 (dist ビルド) の
  出力そのもので、Python 版の出力が完全一致することを
  `tests/test_contract.py` で固定している。再生成手順: Node 版
  リポジトリで `npm run build` し、`dist/src/convert.js` の
  各パーサを実フィクスチャへ通して戻り値を JSON 化し、本
  フォルダへ置く
- 表現差として意図的に残しているもの: 形式を認識できない応答
  への例外は ValueError (文面は同一)、`normalize_saitama_datetime`
  は ISO 8601 以外の旧来表記を受け付けない (タイムゾーンの無い
  ISO 表記は JST として解釈する)、数値文字参照のコードポイント
  が有効範囲外の場合は参照文字列のまま残す、Yahoo 巡回と drafts
  の並びは対象県の順序で決定的 (Node 版は取得完了順で不定)、
  既定の取得は UTF-8 として復号できない応答を例外にする
  (Node 版は置換文字で復号する)

## テスト

```sh
python -m unittest discover -s tests   # 50件 (変換23 + 巡回15 + 契約12)
```

ローカル開発では未インストールでも回せるよう、テストが兄弟
リポジトリ `aegis-lib-core-py` の src を自動で参照する。配布時は
`pip install ../aegis-lib-core-py` のように依存を導入すること。
