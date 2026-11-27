#!/usr/bin/env python3
"""本体抽出インデックス（bodies_index.jsonl）を会社別データセットに集計する。

訂正報告書の扱い（このパーツの規則）:
  会社・期間（EDINETコード × 期首 × 期末）ごとに、原報告（120）と
  それに届く訂正（130）を候補とする。値は項目単位で決める:
  原報告の値を土台に、提出日時の新しい訂正が値を持つ項目は
  その訂正の値で上書きする（訂正のXBRLは訂正箇所のみを含むことが
  あるため、書類単位ではなく項目単位で優先する）。
  給与（平均年間給与）の値がどの書類から採用されたかは value_doc_id に残す（他の項目の採用元は残さない）。

出力:
  - 会社別CSV（EDINETコードごとに最新の期間の1行）
  - カバレッジJSON（対象・取得・抽出の件数と失敗理由）を
    CSVと同じ場所に <CSV名>.coverage.json として書く。

数値はいずれも提出会社本体の個別（非連結）値である。

使い方: python3 edinet_bodies_aggregate.py bodies_index.jsonl 出力.csv
出典: EDINET閲覧（提出）サイト（金融庁）をもとに作成
"""
import csv
import json
import os
import sys
from collections import Counter

FIELDS = ("average_annual_salary_jpy", "average_age_years",
          "average_length_of_service_years", "number_of_employees",
          "salary_yoy_change_ratio")
OUT_COLUMNS = ["edinet_code", "sec_code", "company_name", "period_start",
               "period_end", "submit_date_time", "value_doc_id",
               "corrections_applied", "average_annual_salary_jpy",
               "average_age_years", "average_length_of_service_years",
               "number_of_employees", "salary_yoy_change_ratio"]


def main(index_path, out_csv):
    rows = []
    with open(index_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))

    # カバレッジ（インデックス全行＝対象書類ベース）
    status = Counter(r.get("extraction_status") for r in rows)
    failures = [{"doc_id": r["doc_id"], "company_name": r.get("company_name"),
                 "reason": r.get("error") or ("欠損項目: " + ",".join(r.get("missing_fields") or []))}
                for r in rows if r.get("extraction_status") != "ok"]
    coverage = {
        "target_filings": len(rows),
        "original_reports": sum(1 for r in rows if not r.get("is_correction")),
        "corrections": sum(1 for r in rows if r.get("is_correction")),
        "extracted_ok": status.get("ok", 0),
        "missing_values": status.get("missing_values", 0),
        "parse_failed": status.get("parse_failed", 0),
        "not_fetched": status.get("not_fetched", 0),
        "failures": failures,
        "note": "数値は提出会社本体の個別（非連結）値（コンテキスト "
                "CurrentYearInstant_NonConsolidatedMember）。",
    }

    # 会社・期間ごとに項目単位で訂正を適用する
    groups = {}
    for r in rows:
        if r.get("extraction_status") not in ("ok", "missing_values"):
            continue
        key = (r.get("edinet_code"), r.get("period_start"), r.get("period_end"))
        groups.setdefault(key, []).append(r)

    periods = []
    for (edinet_code, p_start, p_end), cands in groups.items():
        originals = [r for r in cands if not r.get("is_correction")]
        corrections = sorted((r for r in cands if r.get("is_correction")),
                              key=lambda r: r.get("submit_date_time") or "")
        base = originals[0] if originals else corrections[0]
        merged = dict(base)
        applied = []
        value_doc = base["doc_id"]
        chain = ([base] if base in originals else []) + corrections
        for r in chain:
            for k in FIELDS:
                if r.get(k) is not None:
                    merged[k] = r[k]
                    if k == "average_annual_salary_jpy":
                        value_doc = r["doc_id"]
            if r.get("is_correction"):
                applied.append(r["doc_id"])
        merged["value_doc_id"] = value_doc
        merged["corrections_applied"] = ";".join(applied)
        merged["submit_date_time"] = (corrections[-1] if corrections else base).get("submit_date_time")
        periods.append(merged)

    # 会社ごとに最新の期間を選ぶ
    by_company = {}
    for m in periods:
        cur = by_company.get(m["edinet_code"])
        if cur is None or (m.get("period_end") or "") > (cur.get("period_end") or ""):
            by_company[m["edinet_code"]] = m
    companies = sorted(by_company.values(),
                       key=lambda m: -(m.get("average_annual_salary_jpy") or 0))
    coverage["companies"] = len(companies)
    coverage["company_periods"] = len(periods)

    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=OUT_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for m in companies:
            w.writerow(m)
    cov_path = out_csv + ".coverage.json"
    with open(cov_path, "w", encoding="utf-8") as f:
        json.dump(coverage, f, ensure_ascii=False, indent=2)
    print("会社別データセット: %d社（%d期間） -> %s" % (len(companies), len(periods), out_csv))
    print("カバレッジ: 対象 %d件 / 抽出成功 %d件 / 一部欠損 %d件 / 失敗 %d件 -> %s"
          % (coverage["target_filings"], coverage["extracted_ok"],
             coverage["missing_values"],
             coverage["parse_failed"] + coverage["not_fetched"], cov_path))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
