"""YouTube Data API v3 を使って、キーワードで動画を検索するスクリプト。

前提:
  1. Google Cloud プロジェクトで YouTube Data API v3 を有効化する。
     https://console.cloud.google.com/apis/library/youtube.googleapis.com
  2. 「認証情報」→「API キーを作成」で API キーを発行し、
     .env.example を .env にコピーして YOUTUBE_API_KEY に設定する。
  3. pip install -r requirements.txt

使い方:
  python youtube_search.py "Python 入門"
  python youtube_search.py "Python 入門" -n 20 --order viewCount
  python youtube_search.py "料理 レシピ" --after 2026-01-01 --csv result.csv

公開データの検索だけなので OAuth は不要 (API キーのみ)。
クォータ: search.list は 1 回 100 ユニット、videos.list は 1 回 1 ユニット
(1 日の上限はデフォルト 10,000 ユニット)。
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# search.list が 1 リクエストで返せる最大件数
MAX_PER_PAGE = 50

ORDER_CHOICES = ["relevance", "date", "viewCount", "rating", "title"]


def get_youtube_client():
    api_key = os.getenv("YOUTUBE_API_KEY")
    if not api_key:
        sys.exit(
            "YOUTUBE_API_KEY が設定されていません。"
            ".env.example を .env にコピーして API キーを書いてください。"
        )
    return build("youtube", "v3", developerKey=api_key, cache_discovery=False)


def to_rfc3339(date_str: str) -> str:
    """YYYY-MM-DD を API が求める RFC 3339 形式 (UTC) に変換する。"""
    dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def search_videos(
    keyword: str,
    max_results: int = 10,
    order: str = "relevance",
    published_after: str | None = None,
    published_before: str | None = None,
    region_code: str | None = "JP",
    relevance_language: str | None = "ja",
    with_stats: bool = True,
) -> list[dict]:
    """キーワードで動画を検索し、動画情報の辞書のリストを返す。

    max_results が 50 を超える場合はページングして取得する。
    with_stats=True なら videos.list で再生回数・高評価数・長さも取得する。
    """
    youtube = get_youtube_client()

    params: dict = {
        "q": keyword,
        "part": "snippet",
        "type": "video",
        "order": order,
    }
    if published_after:
        params["publishedAfter"] = to_rfc3339(published_after)
    if published_before:
        params["publishedBefore"] = to_rfc3339(published_before)
    if region_code:
        params["regionCode"] = region_code
    if relevance_language:
        params["relevanceLanguage"] = relevance_language

    videos: list[dict] = []
    page_token: str | None = None
    while len(videos) < max_results:
        params["maxResults"] = min(MAX_PER_PAGE, max_results - len(videos))
        if page_token:
            params["pageToken"] = page_token
        response = youtube.search().list(**params).execute()

        for item in response.get("items", []):
            snippet = item["snippet"]
            video_id = item["id"]["videoId"]
            videos.append(
                {
                    "video_id": video_id,
                    "title": html.unescape(snippet["title"]),
                    "channel": html.unescape(snippet["channelTitle"]),
                    "published_at": snippet["publishedAt"],
                    "description": html.unescape(snippet["description"]),
                    "url": f"https://www.youtube.com/watch?v={video_id}",
                    "thumbnail": snippet["thumbnails"].get("high", {}).get("url", ""),
                }
            )

        page_token = response.get("nextPageToken")
        if not page_token:
            break

    if with_stats and videos:
        add_statistics(youtube, videos)

    return videos


def add_statistics(youtube, videos: list[dict]) -> None:
    """videos.list で再生回数などを取得し、各動画の辞書に追加する。"""
    by_id = {v["video_id"]: v for v in videos}
    ids = list(by_id)
    for i in range(0, len(ids), MAX_PER_PAGE):
        response = (
            youtube.videos()
            .list(part="statistics,contentDetails", id=",".join(ids[i : i + MAX_PER_PAGE]))
            .execute()
        )
        for item in response.get("items", []):
            stats = item.get("statistics", {})
            video = by_id[item["id"]]
            video["view_count"] = int(stats.get("viewCount", 0))
            # 高評価数・コメント数は非公開にされている場合がある
            video["like_count"] = int(stats["likeCount"]) if "likeCount" in stats else None
            video["comment_count"] = (
                int(stats["commentCount"]) if "commentCount" in stats else None
            )
            video["duration"] = format_duration(item["contentDetails"].get("duration", ""))


def format_duration(iso: str) -> str:
    """ISO 8601 の長さ (例: PT1H2M3S) を 1:02:03 形式にする。"""
    if not iso.startswith("PT"):
        return iso
    h = m = s = 0
    num = ""
    for ch in iso[2:]:
        if ch.isdigit():
            num += ch
        else:
            value = int(num or 0)
            if ch == "H":
                h = value
            elif ch == "M":
                m = value
            elif ch == "S":
                s = value
            num = ""
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def print_videos(videos: list[dict]) -> None:
    for i, v in enumerate(videos, 1):
        published = v["published_at"][:10]
        print(f"{i:>3}. {v['title']}")
        line = f"     {v['channel']} | {published}"
        if "view_count" in v:
            line += f" | 再生 {v['view_count']:,} 回"
            if v.get("like_count") is not None:
                line += f" | 高評価 {v['like_count']:,}"
            line += f" | {v['duration']}"
        print(line)
        print(f"     {v['url']}")
        print()


def save_csv(videos: list[dict], path: Path) -> None:
    fields = [k for k in videos[0] if k != "description"] + ["description"]
    # Excel で文字化けしないよう BOM 付き UTF-8 で保存
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(videos)


def save_json(videos: list[dict], path: Path) -> None:
    path.write_text(json.dumps(videos, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="YouTube でキーワード検索して動画一覧を表示する")
    parser.add_argument("keyword", help="検索キーワード")
    parser.add_argument("-n", "--max-results", type=int, default=10, help="取得件数 (既定: 10)")
    parser.add_argument(
        "--order", choices=ORDER_CHOICES, default="relevance", help="並び順 (既定: relevance)"
    )
    parser.add_argument("--after", metavar="YYYY-MM-DD", help="この日以降に公開された動画のみ")
    parser.add_argument("--before", metavar="YYYY-MM-DD", help="この日より前に公開された動画のみ")
    parser.add_argument("--region", default="JP", help="地域コード (既定: JP)")
    parser.add_argument("--lang", default="ja", help="優先する言語 (既定: ja)")
    parser.add_argument(
        "--no-stats", action="store_true", help="再生回数などを取得しない (クォータ節約)"
    )
    parser.add_argument("--csv", type=Path, help="結果を CSV に保存するパス")
    parser.add_argument("--json", type=Path, help="結果を JSON に保存するパス")
    args = parser.parse_args()

    if args.max_results < 1:
        parser.error("--max-results は 1 以上を指定してください")

    try:
        videos = search_videos(
            args.keyword,
            max_results=args.max_results,
            order=args.order,
            published_after=args.after,
            published_before=args.before,
            region_code=args.region or None,
            relevance_language=args.lang or None,
            with_stats=not args.no_stats,
        )
    except ValueError as e:
        sys.exit(f"日付の形式が正しくありません (YYYY-MM-DD): {e}")
    except HttpError as e:
        sys.exit(f"YouTube API エラー: {e.status_code} {e.reason}")

    if not videos:
        print("該当する動画は見つかりませんでした。")
        return

    print(f"「{args.keyword}」の検索結果: {len(videos)} 件\n")
    print_videos(videos)

    if args.csv:
        save_csv(videos, args.csv)
        print(f"CSV に保存しました: {args.csv}")
    if args.json:
        save_json(videos, args.json)
        print(f"JSON に保存しました: {args.json}")


if __name__ == "__main__":
    main()
