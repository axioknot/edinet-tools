#!/usr/bin/env python3
"""書類一覧APIの生JSON群から「日付 × 書類種別 × 提出者区分」の
提出件数を集計する。

入力ディレクトリ内の documents_*.json（書類一覧APIのレスポンス）を
すべて読む。使う項目は公式『EDINET API仕様書（Version 2）』に基づく:
  metadata.parameter.date（対象日）, results[].docTypeCode（書類種別コード）,
  results[].secCode（証券コード）, results[].fundCode（ファンドコード）,
  results[].xbrlFlag / csvFlag（XBRL・CSVの有無）

提出者区分はメタ情報から次のとおり機械的に分ける（独自の判定であり、
EDINET公式の分類ではない）:
  fundCode がある      -> ファンド
  secCode がある       -> 上場会社等
  どちらもない         -> その他（証券コードなし）

集計には提出者名（filerName）を使わない。大量保有報告書の提出者には
個人名が含まれるため、氏名は集計・可視化の対象にしない。

書類種別コードの名称は仕様書別紙（様式コードリスト）の主なコードのみ
対応づけ、表にないコードはコードのまま出す。

使い方: python3 edinet_aggregate.py 入力ディレクトリ 出力.csv
出典: EDINET閲覧（提出）サイトをもとに作成
"""
import csv
import glob
import json
import os
import sys
from collections import defaultdict

DOC_TYPE_NAMES = {
    "120": "有価証券報告書",
    "130": "訂正有価証券報告書",
    "140": "四半期報告書",
    "150": "訂正四半期報告書",
    "160": "半期報告書",
    "170": "訂正半期報告書",
    "180": "臨時報告書",
    "190": "訂正臨時報告書",
    "200": "有価証券届出書",
    "220": "自己株券買付状況報告書",
    "235": "内部統制報告書",
    "236": "訂正内部統制報告書",
    "240": "確認書",
    "350": "大量保有報告書",
    "360": "訂正大量保有報告書",
}


def filer_category(r):
    if r.get("fundCode"):
        return "ファンド"
    if r.get("secCode"):
        return "上場会社等"
    return "その他（証券コードなし）"


def main(src_dir, dst):
    groups = defaultdict(lambda: {"count": 0, "xbrl": 0, "csv": 0})
    files = sorted(glob.glob(os.path.join(src_dir, "documents_*.json")))
    total = 0
    for path in files:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        meta = data.get("metadata", {})
        day = (meta.get("parameter") or {}).get("date", "")
        if not day:
            # ファイル名 documents_YYYY-MM-DD.json から補う
            base = os.path.basename(path)
            day = base[len("documents_"):-len(".json")]
        for r in data.get("results") or []:
            total += 1
            code = str(r.get("docTypeCode") or "")
            key = (day, code, filer_category(r))
            g = groups[key]
            g["count"] += 1
            if str(r.get("xbrlFlag")) == "1":
                g["xbrl"] += 1
            if str(r.get("csvFlag")) == "1":
                g["csv"] += 1
    with open(dst, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "doc_type_code", "doc_type_name", "filer_category",
                    "count", "xbrl_count", "csv_count"])
        for (day, code, cat), g in sorted(groups.items()):
            name = DOC_TYPE_NAMES.get(code, f"コード{code}")
            w.writerow([day, code, name, cat, g["count"], g["xbrl"], g["csv"]])
    print(f"files: {len(files)}, records: {total}, groups: {len(groups)} -> {dst}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
