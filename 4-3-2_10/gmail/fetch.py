"""Gmail からスレッドを取得する。

- 一覧は軽い metadata 形式で取り、前回から変化のないスレッドは読み込み直さない(historyId で判定)
- 本文(full 形式)は判定に必要な最新メッセージと、詳細を開いたスレッドだけ取得する
- キャッシュはサーバーのメモリ上だけに置く(ファイルには保存しない)
- メールの既読状態は変えない(取得 API は既読にしない)
"""

import time

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

import config
from gmail.parse import parse_message, parse_thread

METADATA_HEADERS = [
    "From", "To", "Cc", "Subject", "Date",
    "List-Unsubscribe", "Precedence", "Auto-Submitted",  # メルマガ・自動送信の判定用
]
BATCH_SIZE = 25

# (アカウント, スレッドID) -> (historyId, metadata 形式の生データ)
_thread_cache = {}
# (アカウント, メッセージID) -> (本文テキスト, 添付ファイル名)
_body_cache = {}
# アカウント -> 自分の送信元アドレス一覧
_my_addresses_cache = {}


class GmailError(Exception):
    pass


def forget_thread(account, thread_id):
    """変更したスレッドのキャッシュを捨てる(次の取得で読み込み直す)。"""
    _thread_cache.pop((account, thread_id), None)


class GmailClient:
    def __init__(self, creds, account):
        self.service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        self.account = account.lower()
        self.failed_count = 0  # 利用制限などで読み込めなかった件数(画面で知らせる)

    @property
    def my_addresses(self):
        """自分の送信元アドレス(エイリアス含む)。返信済みかどうかの判定に使う。"""
        if self.account not in _my_addresses_cache:
            addresses = {self.account}
            try:
                res = self._call(self.service.users().settings().sendAs().list(userId="me"))
                addresses.update(s["sendAsEmail"].lower() for s in res.get("sendAs", []))
            except GmailError:
                pass
            _my_addresses_cache[self.account] = addresses
        return _my_addresses_cache[self.account]

    def labels(self):
        """ラベル ID → 名前。表示するのはユーザーが作ったラベルだけ。"""
        res = self._call(self.service.users().labels().list(userId="me"))
        return {l["id"]: l["name"] for l in res.get("labels", []) if l.get("type") == "user"}

    # ---- 取得 ----

    def list_threads(self, days, max_threads):
        """過去 days 日分のスレッドと、未対応の管理ラベルが付いたスレッドを返す。"""
        label_names = self.labels()

        # 未対応の管理ラベルが付いたものは期間に関係なく取得する
        open_names = {config.managed_label_name(n) for n in config.OPEN_LABELS}
        found = {}  # スレッドID -> historyId(並び順を保つ)
        for label_id in [i for i, name in label_names.items() if name in open_names]:
            for tid, hid in self._list_ids(config.MAX_THREADS_LIMIT, labelIds=[label_id]):
                found.setdefault(tid, hid)

        # 受信・送信の両方(アーカイブ済みも含む。迷惑メール・ゴミ箱は除く)
        for tid, hid in self._list_ids(max_threads, q=f"newer_than:{days}d -in:chats"):
            found.setdefault(tid, hid)

        # 前回から変化があったスレッドだけ読み込む
        changed = [
            tid for tid, hid in found.items()
            if _thread_cache.get((self.account, tid), (None,))[0] != hid
        ]
        for tid, raw in self._batch_get(changed, self._metadata_request).items():
            _thread_cache[(self.account, tid)] = (found[tid], raw)
        self._prune(_thread_cache, set(found))

        threads = []
        for tid in found:
            cached = _thread_cache.get((self.account, tid))
            thread = cached and parse_thread(cached[1], self.account, self.my_addresses, label_names)
            if thread:
                threads.append(thread)
        return threads

    def load_bodies(self, messages):
        """指定メッセージの本文を読み込む(読み込み済みのものは取り直さない)。"""
        missing = [m.message_id for m in messages if (self.account, m.message_id) not in _body_cache]
        for mid, raw in self._batch_get(missing, self._full_message_request).items():
            parsed = parse_message(raw, self.account, self.my_addresses, {})
            _body_cache[(self.account, mid)] = (parsed.body_text or "", parsed.attachments)
        for m in messages:
            cached = _body_cache.get((self.account, m.message_id))
            if cached:
                m.body_text, m.attachments = cached

    def prune_bodies(self, keep_message_ids):
        """一覧に出ていないメッセージの本文をメモリから消す。"""
        self._prune(_body_cache, set(keep_message_ids))

    def get_thread(self, thread_id):
        """本文を含むスレッドを 1 件取得する(詳細表示用)。"""
        raw = self._call(self.service.users().threads().get(userId="me", id=thread_id, format="full"))
        return parse_thread(raw, self.account, self.my_addresses, self.labels())

    # ---- 内部処理 ----

    def _prune(self, cache, keep_ids):
        for key in [k for k in cache if k[0] == self.account and k[1] not in keep_ids]:
            del cache[key]

    def _list_ids(self, max_threads, **params):
        items, page_token = [], None
        while len(items) < max_threads:
            res = self._call(
                self.service.users().threads().list(
                    userId="me",
                    maxResults=min(100, max_threads - len(items)),
                    pageToken=page_token,
                    **params,
                )
            )
            items.extend((t["id"], t.get("historyId")) for t in res.get("threads", []))
            page_token = res.get("nextPageToken")
            if not page_token:
                break
        return items[:max_threads]

    def _batch_get(self, ids, make_request):
        results, failed = {}, []

        def callback(request_id, response, exception):
            if exception is None:
                results[request_id] = response
            else:
                failed.append(request_id)

        for start in range(0, len(ids), BATCH_SIZE):
            batch = self.service.new_batch_http_request(callback=callback)
            for item_id in ids[start : start + BATCH_SIZE]:
                batch.add(make_request(item_id), request_id=item_id)
            batch.execute()

        # 制限に引っかかったものは、間隔をあけて 1 件ずつ取り直す
        for item_id in failed:
            try:
                results[item_id] = self._call(make_request(item_id))
            except GmailError:
                self.failed_count += 1
        return results

    def _metadata_request(self, thread_id):
        return self.service.users().threads().get(
            userId="me", id=thread_id, format="metadata", metadataHeaders=METADATA_HEADERS
        )

    def _full_message_request(self, message_id):
        return self.service.users().messages().get(userId="me", id=message_id, format="full")

    def _call(self, request, retries=4):
        """API を呼ぶ。利用制限(429/403 rateLimit)と一時的なエラーは待って再試行する。"""
        delay = 1.0
        for attempt in range(retries + 1):
            try:
                return request.execute()
            except HttpError as e:
                status = e.resp.status
                retryable = status in (429, 500, 502, 503) or (
                    status == 403 and "rateLimit" in str(e.content)
                )
                if retryable and attempt < retries:
                    time.sleep(delay)
                    delay *= 2
                    continue
                if status in (429, 403) and retryable:
                    raise GmailError("Gmail API の利用制限に達しました。1 分ほど待ってからもう一度取得してください。")
                if status == 403 and "insufficient" in str(e.content).lower():
                    raise GmailError("この操作の権限がありません。設定画面で「権限を追加」から連携し直してください。")
                if status == 404:
                    raise GmailError("メールが見つかりません(削除された可能性があります)。")
                raise GmailError(f"Gmail API でエラーが発生しました(HTTP {status})。")
