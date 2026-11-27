#!/usr/bin/env python3
"""EDINET 書類取得APIで、書類の本体を1件取得して保存する。

仕様は公式『EDINET API仕様書（Version 2）』§3-2 に基づく:
  エンドポイント: https://api.edinet-fsa.go.jp/api/v2/documents/{書類管理番号}
  パラメータ: type（取得する内容の種別）, Subscription-Key（APIキー、
              クエリパラメータで渡す）
    type=1  提出本文書及び監査報告書（ZIP、XBRL を含む。xbrlFlag=1 の書類のみ）
    type=5  CSV（ZIP、XBRL データを CSV 変換したもの。csvFlag=1 の書類のみ）
  成否の判定は HTTP ステータスではなくレスポンスの Content-Type で行う
  （仕様書 §3-3。エラー時も HTTP 200 で JSON のエラー本文が返る）。
  エラー本文は保存せず、内容を表示して異常終了する。

保存先は <出力先>/<書類管理番号>/ で、ZIP 本体（document_type<type>.zip）と
その展開ファイルが入る。edinet_bodies_collect.py はこのスクリプトを
部品として呼び、保存された CSV から従業員指標を抽出する。

APIキーは環境変数 EDINET_API_KEY から読む（edinet_collect.py と同じ）。
キーの発行方法は README の「APIキーの取得」を見てください。

使い方:
  python3 edinet_fetch_document.py <書類管理番号> [--type 1|5] [--out-dir 保存先]
  --out-dir の既定は ./bodies
"""
import io
import json
import os
import sys
import urllib.parse
import urllib.request
import zipfile

BASE = "https://api.edinet-fsa.go.jp/api/v2/documents"
UA = "edinet-tools/0.2 (EDINET API client; python standard library only)"
REGISTRATION_URL = "https://api.edinet-fsa.go.jp/api/auth/index.aspx?mode=1"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def fetch_document(key, doc_id, doc_type):
    params = {"type": doc_type, "Subscription-Key": key}
    url = BASE + "/" + urllib.parse.quote(doc_id) + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=300) as r:
        ctype = r.headers.get("Content-Type", "")
        return ctype, r.read()


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    doc_id = argv[0]
    doc_type = 5
    out_root = "./bodies"
    if "--type" in argv:
        doc_type = int(argv[argv.index("--type") + 1])
    if "--out-dir" in argv:
        out_root = argv[argv.index("--out-dir") + 1]
    if doc_type not in (1, 5):
        print("only --type 1 or 5 are supported", file=sys.stderr)
        return 2

    key = os.environ.get("EDINET_API_KEY")
    if not key:
        print("ERROR: 環境変数 EDINET_API_KEY が未設定です。", file=sys.stderr)
        print(f"EDINET API の登録ページ（{REGISTRATION_URL}）でアカウント登録（無料）を行い、APIキーを発行してください。", file=sys.stderr)
        return 2

    ctype, body = fetch_document(key, doc_id, doc_type)
    print(f"documentID={doc_id} type={doc_type} Content-Type={ctype} bytes={len(body)}")
    if "json" in ctype.lower() or body[:1] in (b"{",):
        # エラー応答（仕様書 §3-3）: 表示だけして保存しない
        try:
            err = json.loads(body.decode("utf-8"))
        except Exception:
            err = {"raw": body[:200].decode("utf-8", "replace")}
        print(f"API error body: {json.dumps(err, ensure_ascii=False)}", file=sys.stderr)
        return 1
    if not zipfile.is_zipfile(io.BytesIO(body)):
        print(f"unexpected payload (not a ZIP): first bytes {body[:16]!r}", file=sys.stderr)
        return 1

    out_dir = os.path.join(out_root, doc_id)
    os.makedirs(out_dir, exist_ok=True)
    zip_name = f"document_type{doc_type}.zip"
    with open(os.path.join(out_dir, zip_name), "wb") as f:
        f.write(body)
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        names = z.namelist()
        z.extractall(out_dir)
    print(f"saved: {os.path.join(out_dir, zip_name)}")
    for n in names:
        print(f"  zip entry: {n}")
    print("DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
