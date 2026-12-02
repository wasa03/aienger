# YouTube 動画検索スクリプト

YouTube Data API v3 を使って、キーワードで動画を検索し、タイトル・チャンネル・公開日・再生回数などを一覧表示します。CSV / JSON への保存もできます。

## 準備

公開動画の検索だけなので、OAuth ではなく **API キー**を使います。

1. [Google Cloud Console](https://console.cloud.google.com/) でプロジェクトを選択（既存のものでも OK）
2. **YouTube Data API v3** を有効化
3. 「認証情報」→「認証情報を作成」→「API キー」で発行
   - 「キーを制限」で API の制限を YouTube Data API v3 のみにしておくと安全です
4. `.env.example` を `.env` にコピーし、`YOUTUBE_API_KEY` に API キーを書く（`.env` は Git 管理外）
5. ライブラリをインストール

```bash
pip install -r requirements.txt
```

## 画面で検索する（ローカルアプリ）

`start.command` をダブルクリックすると、ブラウザで検索画面（http://127.0.0.1:5070）が開きます。
キーワードを入力して「検索」を押すと、動画タイトルと URL が一覧で表示されます（並び順・件数も選べます）。
終了するときは、起動したターミナルのウィンドウを閉じてください。

ターミナルから起動する場合:

```bash
.venv/bin/python app.py
```

画面からの検索は再生回数を取得しないので、1 回あたり 100 ユニットです。

## コマンドで検索する

```bash
python youtube_search.py "Python 入門"
python youtube_search.py "Python 入門" -n 20 --order viewCount
python youtube_search.py "料理 レシピ" --after 2026-01-01 --csv result.csv
```

| オプション | 説明 |
|---|---|
| `keyword` | 検索キーワード（必須） |
| `-n`, `--max-results` | 取得件数（既定 10。50 を超えると自動でページ送り） |
| `--order` | 並び順：`relevance`（関連度）/ `date`（新しい順）/ `viewCount`（再生回数）/ `rating`（評価）/ `title` |
| `--after` / `--before` | 公開日で絞り込み（`YYYY-MM-DD`） |
| `--region` | 地域コード（既定 `JP`） |
| `--lang` | 優先する言語（既定 `ja`） |
| `--no-stats` | 再生回数・高評価数・長さを取得しない |
| `--csv` / `--json` | 結果をファイルに保存（CSV は Excel で開ける BOM 付き UTF-8） |

## クォータ（1 日の利用上限）

既定の上限は 1 日 10,000 ユニットです。

- 検索（`search.list`）: 1 回 **100 ユニット**（最大 50 件）
- 再生回数などの取得（`videos.list`）: 1 回 1 ユニット（最大 50 件）

1 回の実行で 10 件なら約 101 ユニット、1 日およそ 100 回検索できます。

## 他のコードから使う

```python
from youtube_search import search_videos
videos = search_videos("Python 入門", max_results=5, order="viewCount")
for v in videos:
    print(v["title"], v["view_count"], v["url"])
```
