#!/usr/bin/env python3
"""集計CSVから可視化HTMLと通知文を作る。

可視化は、集計に含まれる直近の日を対象に、書類種別ごとの提出件数を
棒グラフ（SVG）で示す。通知文は、直近日の総件数と主な書類種別、
前日（集計内の直前の日）との比較を示す。

使い方: python3 edinet_report.py 集計.csv 出力.html 通知文.txt
出典: EDINET閲覧（提出）サイト（金融庁）をもとに作成
（公共データ利用規約（第1.0版）に基づき、出典と加工の主体を明示する）
HTMLの様式は分析基盤の共通レポートテンプレート（analysis-hub）に従う。
"""
import csv
import json
import os
import sys
import urllib.request
from collections import defaultdict

SOURCE = "出典: EDINET閲覧（提出）サイト（https://disclosure2.edinet-fsa.go.jp/）をもとに作成"
COLORS = ["#3b6ea5", "#54823F", "#A87A1D", "#8d6e9f", "#3F8896", "#b5542d"]


def load(path):
    rows = []
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            row["count"] = int(row["count"])
            rows.append(row)
    return rows


def svg_bars(type_counts, types):
    w, h, pad = 960, 320, 44
    top = max((type_counts[t] for t in types), default=1)
    bw = (w - pad * 2) / max(len(types), 1)
    parts = ['<svg viewBox="0 0 %d %d" xmlns="http://www.w3.org/2000/svg" role="img">' % (w, h)]
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#8A877C"/>' % (pad, h - pad, w - pad, h - pad))
    for i, t in enumerate(types):
        v = type_counts[t]
        if not v:
            continue
        x = pad + i * bw
        bh = (h - pad * 2) * v / top
        y = h - pad - bh
        parts.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"><title>%s: %s件</title></rect>' % (x + 1, y, bw - 2, bh, COLORS[i % len(COLORS)], t, format(v, ",")))
        parts.append('<text x="%.1f" y="%.1f" font-size="13" text-anchor="middle" fill="#1C1C1C">%s</text>' % (x + bw / 2, y - 6, format(v, ",")))
        label = t if len(t) <= 9 else t[:8] + "…"
        parts.append('<text x="%.1f" y="%d" font-size="12" text-anchor="middle" fill="#55534E">%s</text>' % (x + bw / 2, h - pad + 16, label))
    parts.append("</svg>")
    return "".join(parts)


def render_page(title, kicker, h1, lede, body, foot):
    """共通レポートテンプレート（analysis-hub）でページを組み立てる。

    テンプレートが見つからない環境（パーツ単体での利用）では、
    最小限の埋め込み様式にフォールバックする。
    """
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


def main(src, html_out, notify_out):
    rows = load(src)
    if not rows:
        notify_text = "\n".join([
            "【EDINET・提出書類の集計】",
            "集計データがまだありません。APIキーの発行と収集の実行が前提です。",
            SOURCE,
        ])
        body = '<section class="sec"><p>集計データがまだありません。</p></section>'
        foot = "<p>%s</p>" % SOURCE
        html = render_page("EDINET 提出書類の集計", "EDINET FILINGS / DAILY",
                           "EDINET 提出書類の集計", "", body, foot)
        with open(html_out, "w", encoding="utf-8") as f:
            f.write(html)
        with open(notify_out, "w", encoding="utf-8") as f:
            f.write(notify_text + "\n")
        print(notify_text)
        return

    dates = sorted({r["date"] for r in rows})
    last = dates[-1]
    prev = dates[-2] if len(dates) > 1 else None

    type_counts = defaultdict(int)
    cat_counts = defaultdict(int)
    for r in rows:
        if r["date"] == last:
            type_counts[r["doc_type_name"]] += r["count"]
            cat_counts[r["filer_category"]] += r["count"]
    last_total = sum(type_counts.values())
    types = [t for t, _ in sorted(type_counts.items(), key=lambda kv: -kv[1])[:6]]

    lines = ["【EDINET・提出書類の集計】",
             "対象日: %s" % last]
    if prev:
        prev_total = sum(r["count"] for r in rows if r["date"] == prev)
        d = last_total - prev_total
        sign = "+" if d >= 0 else ""
        lines.append("提出件数: %s件（前日 %s は %s件、%s%s件）" % (format(last_total, ","), prev, format(prev_total, ","), sign, format(d, ",")))
    else:
        lines.append("提出件数: %s件" % format(last_total, ","))
    top3 = sorted(type_counts.items(), key=lambda kv: -kv[1])[:3]
    lines.append("主な書類: " + "、".join("%s %s件" % (t, format(c, ",")) for t, c in top3))
    lines.append(SOURCE)
    notify_text = "\n".join(lines)

    chart = '<div class="chart">%s</div>' % svg_bars(type_counts, types)
    body = section("01", "CHART", "%s の書類種別ごとの提出件数" % last, chart)
    cat_rows = "".join(
        "<tr><th>%s</th><td>%s件</td></tr>" % (c, format(n, ","))
        for c, n in sorted(cat_counts.items(), key=lambda kv: -kv[1]))
    body += section("02", "FILERS", "提出者区分ごとの件数",
                    '<table class="data">%s</table>' % cat_rows)
    foot = "<p>%s</p>" % SOURCE
    html = render_page("EDINET 提出書類の動向（%s）" % last, "EDINET FILINGS / DAILY",
                       "EDINET 提出書類の動向 — %s" % last, "", body, foot)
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
