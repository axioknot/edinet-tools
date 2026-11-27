#!/usr/bin/env python3
"""EDINET 書類本体（XBRL→CSV変換）の取得と従業員指標の抽出。

書類一覧APIで集めたメタ情報（documents_*.json）から対象を絞り、
書類取得API type=5（XBRLデータをCSV変換したZIP）を低頻度で取得して、
提出会社の状況（従業員の状況）から次の項目を抽出し、
bodies_index.jsonl に1書類1行で蓄積する。

  平均年間給与 / 平均年齢 / 平均勤続年数 / 従業員数 /
  平均年間給与の対前年度増減率（提出者拡張要素がある場合のみ）

対象の絞り込み:
  - docTypeCode=120（有価証券報告書）、csvFlag=1、証券コードあり
    （投資信託等の受益証券報告を除外）
  - docTypeCode=130（訂正有価証券報告書）のうち、parentDocID の連鎖を
    たどると上記の対象120に行き着くもの。訂正の値の優先は集計側
    （edinet_bodies_aggregate.py）の規則で扱うため、ここでは原報告と
    訂正の両方を取得し、それぞれ独立した行として記録する。

取得の作法（EDINET利用規約: 短時間の大量アクセス禁止への配慮）:
  - 取得は同梱の edinet_fetch_document.py（環境変数 EDINET_FETCH_HELPER で
    差し替え可）に委譲し、環境変数 EDINET_API_KEY のキーで1件ずつ。
  - リクエスト間隔は既定2秒。既に bodies/<docID>/ にZIPがある書類は飛ばす。
  - APIのエラー応答（HTTP 200 + StatusCode のJSON）が返ったら、その時点で
    全体を打ち切り、エラーを報告して終了する。エラー応答は保存しない。

抽出の前提（2026-11-27の実現可能性確認で実測）:
  - 本文CSVは UTF-16LE・タブ区切り・全項目クォート、9列。
  - 対象コンテキストは CurrentYearInstant_NonConsolidatedMember
    （提出会社の状況＝提出会社本体の個別値。連結値ではない）。
  - 要素IDはタクソノミ共通要素（jpcrp_cor）のため全社横断で使える。
  - 値は「－」（未記載）の場合がある。その場合は欠損として記録する。
  - 金額の単位ずれ対策: 一部の提出者は構造化値が本文テキストブロックの
    表記と10の冪だけずれる（実測では103件中4件）。抽出時にテキストブロックの
    「提出会社の状況」表と照合し、冪のずれは補正して
    salary_scale_corrected を記録、それ以外の不一致は失敗として報告する。

使い方: python3 edinet_bodies_collect.py メタ情報ディレクトリ [--interval 秒]
出典: EDINET閲覧（提出）サイト（金融庁）をもとに作成
"""
import csv
import glob
import html
import io
import json
import os
import re
import subprocess
import sys
import time

CTX = "CurrentYearInstant_NonConsolidatedMember"
EL_SALARY = "jpcrp_cor:AverageAnnualSalaryInformationAboutReportingCompanyInformationAboutEmployees"
EL_AGE = "jpcrp_cor:AverageAgeYearsInformationAboutReportingCompanyInformationAboutEmployees"
EL_SERVICE = "jpcrp_cor:AverageLengthOfServiceYearsInformationAboutReportingCompanyInformationAboutEmployees"
EL_EMPLOYEES = "jpcrp_cor:NumberOfEmployees"
YOY_LOCAL = "ChangeFromPreviousFiscalYearInAverageAnnualSalaryInformationAboutReportingCompanyInformationAboutEmployees"
DEFAULT_HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "edinet_fetch_document.py")


def load_metadata(meta_dir):
    records = {}
    for path in sorted(glob.glob(os.path.join(meta_dir, "documents_*.json"))):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for r in data.get("results") or []:
            if r.get("docID"):
                records[r["docID"]] = r
    return records


def root_of(doc_id, records):
    seen = set()
    cur = doc_id
    while True:
        parent = (records.get(cur) or {}).get("parentDocID")
        if not parent or parent in seen or parent not in records:
            return cur
        seen.add(cur)
        cur = parent


def select_targets(records):
    targets = {}
    for doc_id, r in records.items():
        if (r.get("docTypeCode") == "120" and str(r.get("csvFlag")) == "1"
                and r.get("secCode")):
            targets[doc_id] = r
    corrections = {}
    for doc_id, r in records.items():
        if (r.get("docTypeCode") == "130" and str(r.get("csvFlag")) == "1"
                and r.get("secCode")):
            root = root_of(doc_id, records)
            if root in targets and root != doc_id:
                corrections[doc_id] = (r, root)
    return targets, corrections


def fetch_one(helper, doc_id, out_root):
    proc = subprocess.run(
        [sys.executable, helper, doc_id, "--type", "5",
         "--out-dir", out_root],
        capture_output=True, text=True, timeout=600)
    return proc


def num(raw, kind):
    if raw is None:
        return None
    s = str(raw).strip().replace(",", "")
    if s in ("", "－", "-", "―"):
        return None
    try:
        return int(float(s)) if kind == "int" else float(s)
    except ValueError:
        return None


TEXTBLOCK_EL = "jpcrp_cor:InformationAboutEmployeesTextBlock"


def _cell_text(fragment):
    s = re.sub(r"<[^>]+>", "", html.unescape(fragment))
    s = s.translate(str.maketrans("０１２３４５６７８９．，（）", "0123456789.,()"))
    return re.sub(r"\s+", "", s)


def _cell_number(cell):
    m = re.fullmatch(r"([0-9][0-9,]*\.?[0-9]*)", cell.replace("△", "").replace("-", ""))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def text_block_salary(text):
    """従業員の状況テキストブロックの「提出会社の状況」表から
    平均年間給与（円）を抜く。表の行構造（従業員数／平均年齢／
    平均勤続年数／平均年間給与／増減率）で判定し、表記が（千円）の
    場合は円に直す。抜けない場合は None。"""
    if not text:
        return None
    heading_positions = [m.start() for m in re.finditer("提出会社の状況", text)]
    if not heading_positions:
        return None
    start = heading_positions[-1]
    unit = 1
    result = None
    for m in re.finditer(r"<tr[^>]*>(.*?)</tr>", text, re.S | re.I):
        cells = [_cell_text(c) for c in
                 re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", m.group(1), re.S | re.I)]
        if any("平均年間給与" in c for c in cells):
            if any("千円" in c for c in cells):
                unit = 1000
            continue
        if m.start() < start:
            continue
        nums = [_cell_number(c) for c in cells]
        nums = [n for n in nums if n is not None]
        # データ行の形: 従業員数（整数）・平均年齢（小数）・平均勤続年数
        # （小数）・平均年間給与（大きな数）が並ぶ
        for i in range(len(nums) - 3):
            emp, age, svc, sal = nums[i], nums[i + 1], nums[i + 2], nums[i + 3]
            if age < 100 and svc < 100 and sal >= 10000:
                v = int(sal) * unit
                if 100000 <= v <= 50000000:
                    result = v
        if result is not None:
            break
    if result is not None:
        return result
    # 表がHTMLでなく素のテキストの場合の予備経路: 数値が区切りなしで
    # 連結しているため位置では特定できない。代わりに、見出し直後の
    # 範囲にあるカンマ区切り数値をすべて候補として返す（呼び出し側で
    # 構造化値と突き合わせて判定する）。
    return None


def text_block_salary_candidates(text):
    """素のテキスト表記の場合の給与候補（円）の集合を返す。"""
    if not text:
        return set()
    plain = re.sub(r"<[^>]+>", " ", html.unescape(text))
    plain = plain.translate(str.maketrans("０１２３４５６７８９．，（）％", "0123456789.,()%"))
    plain = re.sub(r"\s+", "", plain)
    idx = plain.rfind("提出会社の状況")
    if idx < 0:
        return set()
    segment = plain[idx:idx + 500]
    hm = re.search(r"平均年間給与\((円|千円)\)", segment)
    if not hm:
        return set()
    unit = 1000 if hm.group(1) == "千円" else 1
    region = segment[hm.end():hm.end() + 120]
    out = set()
    for i in range(len(region)):
        m = re.match(r"\d{1,3}(?:,\d{3})+", region[i:])
        if m:
            v = int(m.group(0).replace(",", "")) * unit
            if 100000 <= v <= 50000000:
                out.add(v)
    return out


def parse_body(meta_dir, doc_id):
    """bodies/<docID>/ の本文CSVから対象コンテキストの項目を抽出する。"""
    doc_dir = os.path.join(meta_dir, "bodies", doc_id)
    csv_dir = os.path.join(doc_dir, "XBRL_TO_CSV")
    files = []
    if os.path.isdir(csv_dir):
        files = [os.path.join(csv_dir, n) for n in os.listdir(csv_dir)
                 if n.endswith(".csv") and "-asr-" in n]
    if not files:
        return None, "本文CSV（-asr-）が見つからない"
    path = max(files, key=lambda p: os.path.getsize(p))
    found = {}
    employees_values = []
    ctx_rows = 0
    text_block = None
    try:
        with io.open(path, encoding="utf-16", newline="") as f:
            for row in csv.reader(f, delimiter="\t"):
                if len(row) < 9:
                    continue
                if row[0] == TEXTBLOCK_EL and text_block is None:
                    text_block = row[8]
                if row[2] != CTX:
                    continue
                ctx_rows += 1
                el, val = row[0], row[8]
                if el == EL_SALARY:
                    found["salary"] = val
                elif el == EL_AGE:
                    found["age"] = val
                elif el == EL_SERVICE:
                    found["service"] = val
                elif el == EL_EMPLOYEES:
                    v = num(val, "int")
                    if v is not None and v not in employees_values:
                        employees_values.append(v)
                elif el.split(":")[-1] == YOY_LOCAL:
                    found["yoy"] = val
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        return None, "CSVの読み取りに失敗: %s" % e
    if ctx_rows == 0:
        return None, "対象コンテキスト（提出会社の状況）の項目がない"
    # コンテキストはあるが全項目が「－」（純粋持株会社等で提出会社本体の
    # 従業員指標を開示していないケース）は、失敗ではなく欠損として扱う。
    values = {
        "average_annual_salary_jpy": num(found.get("salary"), "int"),
        "average_age_years": num(found.get("age"), "float"),
        "average_length_of_service_years": num(found.get("service"), "float"),
        "number_of_employees": employees_values[0] if employees_values else None,
        "salary_yoy_change_ratio": num(found.get("yoy"), "float"),
    }
    # 単位の照合: 一部の提出者は XBRL の金額値がテキストブロックの表記と
    # 10の冪（10^3 / 10^6）だけずれる（decimals の扱いの差異）。
    # テキストブロックの表を正として照合し、冪のずれなら補正して記録し、
    # それ以外の不一致は失敗として報告する。
    salary = values["average_annual_salary_jpy"]
    if salary is not None:
        t_salary = text_block_salary(text_block)
        if t_salary is None:
            # 素のテキスト表記の場合は候補集合と突き合わせる
            cands = text_block_salary_candidates(text_block)
            if salary in cands:
                t_salary = salary
            else:
                scaled = [c for c in cands
                          if c in (salary * 1000, salary * 1000000)
                          or salary in (c * 1000, c * 1000000)]
                if len(scaled) == 1:
                    t_salary = scaled[0]
        if t_salary is not None and salary != t_salary:
            if (salary in (t_salary * 1000, t_salary * 1000000)
                    or t_salary in (salary * 1000, salary * 1000000)):
                values["average_annual_salary_jpy"] = t_salary
                values["_salary_scale_corrected"] = True
            else:
                return None, ("平均年間給与がテキストブロックと不一致 "
                              "(構造化値 %s / テキスト %s)" % (salary, t_salary))
        elif t_salary is None and not (500000 <= salary <= 50000000):
            return None, "平均年間給与が妥当な範囲外（テキスト照合も不可）: %s" % salary
    age = values["average_age_years"]
    if age is not None and not (15 <= age <= 80):
        return None, "平均年齢が妥当な範囲外: %s" % age
    svc = values["average_length_of_service_years"]
    if svc is not None and not (0 <= svc <= 50):
        return None, "平均勤続年数が妥当な範囲外: %s" % svc
    return values, None


def build_index(meta_dir, records, targets, corrections):
    rows = []
    wanted = {}
    for doc_id, r in targets.items():
        wanted[doc_id] = (r, None)
    for doc_id, (r, root) in corrections.items():
        wanted[doc_id] = (r, root)
    for doc_id in sorted(wanted):
        r, root = wanted[doc_id]
        origin = records.get(root) if root else r
        zip_path = os.path.join(meta_dir, "bodies", doc_id, "document_type5.zip")
        if not os.path.exists(zip_path):
            rows.append({
                "doc_id": doc_id, "extraction_status": "not_fetched",
                "error": "本体ZIPが未取得",
                "doc_type_code": r.get("docTypeCode"),
                "company_name": r.get("filerName"),
                "edinet_code": r.get("edinetCode"),
                "sec_code": r.get("secCode"),
            })
            continue
        values, err = parse_body(meta_dir, doc_id)
        row = {
            "doc_id": doc_id,
            "doc_type_code": r.get("docTypeCode"),
            "is_correction": bool(root),
            "corrects_doc_id": root,
            "company_name": r.get("filerName"),
            "edinet_code": r.get("edinetCode"),
            "sec_code": r.get("secCode"),
            "period_start": (origin or r).get("periodStart"),
            "period_end": (origin or r).get("periodEnd"),
            "submit_date_time": r.get("submitDateTime"),
            "doc_description": r.get("docDescription"),
        }
        if err:
            row["extraction_status"] = "parse_failed"
            row["error"] = err
        else:
            if values.pop("_salary_scale_corrected", False):
                row["salary_scale_corrected"] = True
            row.update(values)
            missing = [k for k in ("average_annual_salary_jpy", "average_age_years",
                                   "average_length_of_service_years", "number_of_employees")
                       if values.get(k) is None]
            row["missing_fields"] = missing
            row["extraction_status"] = "ok" if not missing else "missing_values"
        rows.append(row)
    return rows


def main(argv):
    meta_dir = argv[0]
    interval = 2.0
    if "--interval" in argv:
        interval = float(argv[argv.index("--interval") + 1])
    helper = os.environ.get("EDINET_FETCH_HELPER", DEFAULT_HELPER)
    if not os.path.exists(helper):
        print("取得ヘルパーが見つかりません: %s" % helper, file=sys.stderr)
        return 2

    records = load_metadata(meta_dir)
    targets, corrections = select_targets(records)
    todo = []
    for doc_id in sorted(targets):
        todo.append(doc_id)
    for doc_id in sorted(corrections):
        todo.append(doc_id)
    print("対象: 有価証券報告書 %d件 / 訂正（対象に届くもの） %d件"
          % (len(targets), len(corrections)))

    fetched = skipped = 0
    for i, doc_id in enumerate(todo):
        zip_path = os.path.join(meta_dir, "bodies", doc_id, "document_type5.zip")
        if os.path.exists(zip_path):
            skipped += 1
            continue
        if fetched:
            time.sleep(interval)
        proc = fetch_one(helper, doc_id, os.path.join(meta_dir, "bodies"))
        if proc.returncode != 0:
            print("取得に失敗したため全体を打ち切ります: docID=%s" % doc_id,
                  file=sys.stderr)
            print(proc.stdout.strip(), file=sys.stderr)
            print(proc.stderr.strip(), file=sys.stderr)
            return 1
        fetched += 1
        print("取得 %d/%d: %s" % (fetched + skipped, len(todo), doc_id))

    rows = build_index(meta_dir, records, targets, corrections)
    index_path = os.path.join(meta_dir, "bodies_index.jsonl")
    with open(index_path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    ok = sum(1 for r in rows if r.get("extraction_status") == "ok")
    miss = sum(1 for r in rows if r.get("extraction_status") == "missing_values")
    fail = sum(1 for r in rows if r.get("extraction_status") in ("parse_failed", "not_fetched"))
    print("完了: 新規取得 %d件 / 既存スキップ %d件" % (fetched, skipped))
    print("抽出: 成功 %d件 / 一部欠損 %d件 / 失敗 %d件 -> %s" % (ok, miss, fail, index_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
