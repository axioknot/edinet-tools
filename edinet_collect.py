#!/usr/bin/env python3
"""EDINET API v2（金融庁）の書類一覧APIで、日別の提出書類メタ情報を
取得し、生JSONのまま保存する。

仕様は公式『EDINET API仕様書（Version 2）』に基づく:
  エンドポイント: https://api.edinet-fsa.go.jp/api/v2/documents.json
  パラメータ: date（YYYY-MM-DD、1日単位）, type=2（メタデータ＋提出書類一覧）,
              Subscription-Key（APIキー、クエリパラメータで渡す）
  レスポンス: {"metadata": {...}, "results": [ {docID, edinetCode, secCode,
              filerName, docTypeCode, submitDateTime, docDescription,
              xbrlFlag, csvFlag, legalStatus, ...}, ... ]}
  ブラウザ上のスクリプトからは呼べない（クロスドメイン不可）。サーバー側の
  バッチ処理から呼ぶ前提のAPI。

このパーツが取るのは書類一覧APIのメタ情報まで。書類取得APIでの本文・
XBRL・PDFの取得は行わない。

APIキーは環境変数 EDINET_API_KEY から読む。キーの発行には
https://api.edinet-fsa.go.jp/api/auth/index.aspx?mode=1 からの
アカウント登録（メールアドレス、パスワード、多要素認証の設定）と
サインインが必要（無料、登録後にキー発行）。

利用条件: EDINET利用規約により公共データ利用規約（第1.0版）に準拠。
出典の記載と、編集・加工した旨およびその主体の記載を条件に、
複製・公表・商用利用可。機械的取得はAPI経由のみ可（スクレイピング禁止、
利用規約 2.2）。短時間における大量のアクセスは禁止（利用規約 3.2）のため、
日付を回す取得でもリクエスト間に間隔を空ける。

使い方:
  python3 edinet_collect.py 出力先ディレクトリ \
      [--from-date 2026-11-01] [--to-date 2026-11-26]
  日付を省略すると前日1日分を取得する。
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

ENDPOINT = "https://api.edinet-fsa.go.jp/api/v2/documents.json"
UA = "edinet-tools/0.1 (public data accumulation; contact: accounts@axioknot.com)"
REGISTRATION_URL = "https://api.edinet-fsa.go.jp/api/auth/index.aspx?mode=1"


def fetch_one(key, day):
    params = {"date": day.isoformat(), "type": 2, "Subscription-Key": key}
    url = ENDPOINT + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        sys.exit(2)
    out_dir = args[0]

    def opt(name, default=None):
        if name in args:
            return args[args.index(name) + 1]
        return default

    yesterday = date.today() - timedelta(days=1)
    from_s = opt("--from-date", yesterday.isoformat())
    to_s = opt("--to-date", from_s)
    from_d = date.fromisoformat(from_s)
    to_d = date.fromisoformat(to_s)

    key = os.environ.get("EDINET_API_KEY")
    if not key:
        print("ERROR: 環境変数 EDINET_API_KEY が未設定です。", file=sys.stderr)
        print(f"EDINET API の登録ページ（{REGISTRATION_URL}）でアカウント登録（無料）を行い、APIキーを発行してください。", file=sys.stderr)
        sys.exit(2)

    os.makedirs(out_dir, exist_ok=True)
    log_path = os.path.join(out_dir, "runs.jsonl")
    total = 0
    day = from_d
    while day <= to_d:
        try:
            data = fetch_one(key, day)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "ignore")[:300]
            print(f"HTTP {e.code} date={day}: {body}", file=sys.stderr)
            sys.exit(1)
        meta = data.get("metadata", {})
        status = str(meta.get("status", ""))
        if status and status != "200":
            print(f"API status {status} date={day}: {meta.get('message', '')}", file=sys.stderr)
            sys.exit(1)
        results = data.get("results") or []
        fname = f"documents_{day.isoformat()}.json"
        path = os.path.join(out_dir, fname)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "date": day.isoformat(),
               "records": len(results), "file": fname}
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"date={day}: {len(results)} records -> {fname}")
        total += len(results)
        day += timedelta(days=1)
        if day <= to_d:
            # 利用規約 3.2（短時間の大量アクセス禁止）に配慮し間隔を空ける
            time.sleep(1)
    print(f"total records: {total}")


if __name__ == "__main__":
    main()
