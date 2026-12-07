"""Gmail を変更する操作(対応状況ラベルの付け替え・ゴミ箱への移動)。

- 触るのはアプリが管理するラベル(AIメール管理/…)だけ。ユーザーのラベル・未読・受信トレイは変えない
- 削除は「ゴミ箱への移動」のみ(Gmail のゴミ箱から 30 日間は戻せる)。完全削除はしない
- どの操作も、画面でユーザーがボタンを押したときだけ行う
"""

import config
from gmail import fetch

# アカウント -> {ラベル名: ラベルID}(アプリが管理するラベルのみ)
_label_ids = {}


def manual_status(thread):
    """手動で設定した対応状況を返す。(状況, 新しいメールで無効になったか)

    ラベルはその時点のメッセージにだけ付くので、最新メッセージにラベルがなければ
    「設定後に新しいメールが届いた」とみなして自動判定に戻す。
    """
    names = {config.managed_label_name(s): s for s in config.STATUS_LABELS}
    for name in thread.last_message.labels:
        if name in names:
            return names[name], False
    stale = any(name in names for m in thread.messages[:-1] for name in m.labels)
    return None, stale


def set_status(client, thread_id, status):
    """スレッドの対応状況ラベルを付け替える。status が None なら外す(自動判定に戻す)。"""
    if status is not None and status not in config.STATUS_LABELS:
        raise ValueError("unknown status")
    ids = _ensure_labels(client)
    remove = [ids[s] for s in config.STATUS_LABELS if s != status]
    add = [ids[status]] if status else []
    client._call(
        client.service.users().threads().modify(
            userId="me", id=thread_id, body={"addLabelIds": add, "removeLabelIds": remove}
        )
    )
    fetch.forget_thread(client.account, thread_id)


def trash_thread(client, thread_id):
    """スレッドをゴミ箱に移動する(30 日以内なら Gmail から戻せる)。"""
    client._call(client.service.users().threads().trash(userId="me", id=thread_id))
    fetch.forget_thread(client.account, thread_id)


def _ensure_labels(client):
    """管理ラベルがなければ作る。{状況: ラベルID} を返す。"""
    cached = _label_ids.get(client.account)
    if cached and all(s in cached for s in config.STATUS_LABELS):
        return cached

    res = client._call(client.service.users().labels().list(userId="me"))
    by_name = {l["name"]: l["id"] for l in res.get("labels", [])}
    # 親ラベル(AIメール管理)も作っておくと Gmail 上で入れ子に表示される
    for name in [config.LABEL_ROOT] + [config.managed_label_name(s) for s in config.STATUS_LABELS]:
        if name not in by_name:
            created = client._call(
                client.service.users().labels().create(
                    userId="me",
                    body={"name": name, "labelListVisibility": "labelShow", "messageListVisibility": "show"},
                )
            )
            by_name[name] = created["id"]

    ids = {s: by_name[config.managed_label_name(s)] for s in config.STATUS_LABELS}
    _label_ids[client.account] = ids
    return ids
