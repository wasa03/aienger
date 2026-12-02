"""YouTube 動画検索アプリ (ローカル Web 画面)

起動: start.command をダブルクリック
      (または .venv/bin/python app.py を実行し、http://127.0.0.1:5070 を開く)

キーワードを入力すると、動画タイトルと URL を一覧表示する。
検索処理は youtube_search.py の search_videos を使う。
"""

from flask import Flask, render_template, request
from googleapiclient.errors import HttpError

from youtube_search import ORDER_CHOICES, search_videos

app = Flask(__name__)

ORDER_LABELS = {
    "relevance": "関連度順",
    "date": "新しい順",
    "viewCount": "再生回数順",
    "rating": "評価順",
    "title": "タイトル順",
}
COUNT_CHOICES = [10, 20, 30, 50]


@app.route("/")
def index():
    keyword = request.args.get("q", "").strip()
    order = request.args.get("order", "relevance")
    if order not in ORDER_CHOICES:
        order = "relevance"
    try:
        count = int(request.args.get("n", 10))
    except ValueError:
        count = 10
    count = min(max(count, 1), 50)

    videos = None
    error = None
    if keyword:
        try:
            # タイトルと URL だけ出すので再生回数は取らない (クォータ節約)
            videos = search_videos(keyword, max_results=count, order=order, with_stats=False)
        except HttpError as e:
            error = f"YouTube API エラー: {e.status_code} {e.reason}"
        except SystemExit as e:
            # API キー未設定など
            error = str(e)

    return render_template(
        "index.html",
        keyword=keyword,
        order=order,
        count=count,
        videos=videos,
        error=error,
        order_labels=ORDER_LABELS,
        count_choices=COUNT_CHOICES,
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5070, debug=False)
