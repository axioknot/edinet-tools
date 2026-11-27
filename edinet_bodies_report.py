#!/usr/bin/env python3
"""会社別従業員指標データセットから可視化HTMLと通知文を作る。

対象は EDINET の有価証券報告書（および訂正）の本体から抽出した
提出会社本体の個別（非連結）値: 平均年間給与・平均年齢・平均勤続年数・
従業員数。カバレッジ（対象・取得・抽出の件数と失敗理由）は集計CSVに
付随する .coverage.json があれば読み、正直に表示する。

使い方: python3 edinet_bodies_report.py 会社別.csv 出力.html 通知文.txt
出典: EDINET閲覧（提出）サイト（金融庁）をもとに作成
（公共データ利用規約（第1.0版）に基づき、出典と加工の主体を明示する）
HTMLの様式は分析基盤の共通レポートテンプレート（analysis-hub）に従う。
"""
import csv
import json
import os
import statistics
import sys
import urllib.request

SOURCE = "出典: EDINET閲覧（提出）サイト（https://disclosure2.edinet-fsa.go.jp/）をもとに作成"
COLORS = ["#3b6ea5", "#54823F", "#A87A1D", "#8d6e9f", "#3F8896", "#b5542d"]
BUCKETS = [(0, 300, "300万円未満"), (300, 500, "300〜500万円"),
           (500, 700, "500〜700万円"), (700, 900, "700〜900万円"),
           (900, 1100, "900〜1100万円"), (1100, None, "1100万円以上")]


def render_page(title, kicker, h1, lede, body, foot):
    here = os.path.dirname(os.path.abspath(__file__))
    tpl_path = os.path.join(here, "..", "analysis-hub", "report_template.html")
    try:
        with open(tpl_path, encoding="utf-8") as f:
            tpl = f.read()
    except OSError:
        tpl = None
    if tpl is None:
        return ("<!DOCTYPE html>\n<html lang=\"ja\"><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
                "<title>%s</title></head><body><h1>%s</h1>%s%s<footer>%s</footer></body></html>"
                % (title, h1, lede, body, foot))
    page = tpl
    for key, val in (("{{TITLE}}", title), ("{{KICKER}}", kicker), ("{{H1}}", h1),
                     ("{{LEDE}}", lede), ("{{BODY}}", body), ("{{FOOT}}", foot)):
        page = page.replace(key, val)
    return page


def section(no, label, title, inner):
    return ('<section class="sec"><div class="sec-head">'
            '<span class="sec-no">%s</span><span class="sec-label">%s</span><h2>%s</h2>'
            '</div>%s</section>' % (no, label, title, inner))


def svg_bars(counts, labels):
    w, h, pad = 960, 320, 44
    top = max(counts) if counts else 1
    bw = (w - pad * 2) / max(len(labels), 1)
    parts = ['<svg viewBox="0 0 %d %d" xmlns="http://www.w3.org/2000/svg" role="img">' % (w, h)]
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#8A877C"/>' % (pad, h - pad, w - pad, h - pad))
    for i, (v, label) in enumerate(zip(counts, labels)):
        x = pad + i * bw
        if v:
            bh = (h - pad * 2) * v / top
            y = h - pad - bh
            parts.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"><title>%s: %s社</title></rect>'
                         % (x + 1, y, bw - 2, bh, COLORS[i % len(COLORS)], label, v))
            parts.append('<text x="%.1f" y="%.1f" font-size="13" text-anchor="middle" fill="#1C1C1C">%s社</text>'
                         % (x + bw / 2, y - 6, v))
        parts.append('<text x="%.1f" y="%d" font-size="12" text-anchor="middle" fill="#55534E">%s</text>'
                     % (x + bw / 2, h - pad + 16, label))
    parts.append("</svg>")
    return "".join(parts)


def fmt_int(v):
    return format(int(v), ",") if v is not None else "—"


def main(src, html_out, notify_out):
    rows = []
    with open(src, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            for k in ("average_annual_salary_jpy", "number_of_employees"):
                row[k] = int(row[k]) if row.get(k) not in (None, "") else None
            for k in ("average_age_years", "average_length_of_service_years",
                      "salary_yoy_change_ratio"):
                row[k] = float(row[k]) if row.get(k) not in (None, "") else None
            rows.append(row)
    cov = {}
    cov_path = src + ".coverage.json"
    if os.path.exists(cov_path):
        with open(cov_path, encoding="utf-8") as f:
            cov = json.load(f)

    salaries = [r["average_annual_salary_jpy"] for r in rows
                if r["average_annual_salary_jpy"] is not None]
    median = int(statistics.median(salaries)) if salaries else None
    mean = int(statistics.mean(salaries)) if salaries else None
    top = rows[0] if rows else None

    lines = ["【EDINET・会社別の従業員指標（有価証券報告書から抽出）】",
             "対象: 直近30日に提出された有価証券報告書 %s件のうち、会社別データセット %d社"
             % (cov.get("target_filings", "—"), len(rows))]
    if cov:
        lines.append("抽出: 成功 %s件 / 一部欠損 %s件 / 失敗 %s件"
                     % (cov.get("extracted_ok"), cov.get("missing_values"),
                        (cov.get("parse_failed") or 0) + (cov.get("not_fetched") or 0)))
    if median is not None:
        lines.append("平均年間給与: 中央値 %s円 / 平均 %s円（%d社）"
                     % (format(median, ","), format(mean, ","), len(salaries)))
    if top and top["average_annual_salary_jpy"]:
        lines.append("最高: %s %s円（%s現在）"
                     % (top["company_name"], format(top["average_annual_salary_jpy"], ","),
                        top["period_end"]))
    lines.append("数値はいずれも提出会社本体の個別（非連結）値です。")
    lines.append(SOURCE)
    notify_text = "\n".join(lines)

    counts = []
    for lo, hi, _label in BUCKETS:
        counts.append(sum(1 for s in salaries
                          if s >= lo * 10000 and (hi is None or s < hi * 10000)))
    chart = '<div class="chart">%s</div>' % svg_bars(counts, [b[2] for b in BUCKETS])
    body = section("01", "DISTRIBUTION", "平均年間給与の分布（%d社）" % len(salaries), chart)

    if cov:
        cov_rows = "".join([
            "<tr><th>対象書類</th><td>%s件（原報告 %s件・訂正 %s件）</td></tr>"
            % (cov.get("target_filings"), cov.get("original_reports"), cov.get("corrections")),
            "<tr><th>抽出成功</th><td>%s件</td></tr>" % cov.get("extracted_ok"),
            "<tr><th>一部欠損</th><td>%s件</td></tr>" % cov.get("missing_values"),
            "<tr><th>失敗</th><td>%s件</td></tr>"
            % ((cov.get("parse_failed") or 0) + (cov.get("not_fetched") or 0)),
        ])
        fails = cov.get("failures") or []
        if fails:
            items = "".join("<li>%s（%s）: %s</li>"
                            % (f.get("company_name") or f.get("doc_id"), f.get("doc_id"), f.get("reason"))
                            for f in fails[:20])
            cov_rows += "<tr><th>欠損・失敗の内訳</th><td><ul>%s</ul></td></tr>" % items
        cov_rows += ("<tr><th>値の性格</th><td>提出会社本体の個別（非連結）値。"
                     "訂正報告書がある場合は、項目単位で最新の訂正の値を優先する。</td></tr>")
        body += section("02", "COVERAGE", "対象と抽出の結果",
                        '<table class="data">%s</table>' % cov_rows)

    trs = []
    for r in rows:
        yoy = r["salary_yoy_change_ratio"]
        yoy_s = ("%+.1f%%" % (yoy * 100)) if yoy is not None else "—"
        age = r["average_age_years"] if r["average_age_years"] is not None else "—"
        svc = r["average_length_of_service_years"] if r["average_length_of_service_years"] is not None else "—"
        trs.append("<tr><th>%s（%s）</th><td>%s円</td><td>%s歳</td><td>%s年</td><td>%s人</td><td>%s</td><td>%s現在</td></tr>"
                   % (r["company_name"], (r["sec_code"] or "")[:4],
                      fmt_int(r["average_annual_salary_jpy"]), age, svc,
                      fmt_int(r["number_of_employees"]), yoy_s, r["period_end"]))
    head = ("<tr><th>会社</th><td>平均年間給与</td><td>平均年齢</td>"
            "<td>平均勤続年数</td><td>従業員数</td><td>給与の前年比</td><td>期末</td></tr>")
    body += section("03", "COMPANIES", "会社別の一覧（平均年間給与の降順）",
                    '<table class="data">%s%s</table>' % (head, "".join(trs)))
    foot = "<p>%s</p>" % SOURCE
    html = render_page("EDINET 会社別の従業員指標", "EDINET FILINGS / EMPLOYEES",
                       "EDINET 会社別の従業員指標", "", body, foot)
    with open(html_out, "w", encoding="utf-8") as f:
        f.write(html)
    with open(notify_out, "w", encoding="utf-8") as f:
        f.write(notify_text + "\n")
    print(notify_text)

    url = os.environ.get("DISCORD_WEBHOOK_URL")
    if url:
        req = urllib.request.Request(url, data=json.dumps({"content": notify_text}).encode(),
                                     headers={"Content-Type": "application/json", "User-Agent": "edinet-tools/0.1"})
        urllib.request.urlopen(req, timeout=30)
        print("notified: discord webhook")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
