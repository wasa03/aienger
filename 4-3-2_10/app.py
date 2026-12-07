"""Unified Inbox(ローカル Web アプリ)

起動: start.command をダブルクリック、または scripts/install_launchd.sh で自動起動に登録
      http://127.0.0.1:5070 を開く
"""

import logging
import secrets
import sys
import threading
from datetime import datetime

from flask import Flask, abort, jsonify, redirect, render_template, request, session, url_for

import config
from core import rules
from core.models import to_dict
from ai import reply as ai_reply
from ai.client import AIError, model_name
from gmail import actions, auth, drafts
from gmail.fetch import GmailClient, GmailError
from gmail.parse import JST

if not config.FLASK_SECRET_KEY:
    sys.exit(".env の FLASK_SECRET_KEY が未設定です。README の手順で設定してください。")

# アクセスログには OAuth の認可コードなどが URL ごと残るので出力しない
logging.getLogger("werkzeug").setLevel(logging.WARNING)

app = Flask(__name__)
app.config.update(
    SECRET_KEY=config.FLASK_SECRET_KEY,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)

# メールのキャッシュを複数のリクエストが同時に書き換えないようにする
_fetch_lock = threading.Lock()

ALLOWED_HOSTS = {f"127.0.0.1:{config.PORT}", f"localhost:{config.PORT}"}


@app.before_request
def protect():
    # 別サイトから 127.0.0.1 を名乗ってアクセスされる攻撃(DNS リバインディング)を防ぐ
    if request.host not in ALLOWED_HOSTS:
        abort(403)
    # 状態を変える操作は CSRF トークンを確認する
    if request.method == "POST":
        sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
        if not sent or not secrets.compare_digest(sent, session.get("csrf_token", "")):
            abort(403)


@app.after_request
def security_headers(response):
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"
    )
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"  # メール内容をブラウザにキャッシュさせない
    return response


@app.context_processor
def inject_globals():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return {"csrf_token": session["csrf_token"], "config": config}


def _client(email):
    """連携済みアカウントの Gmail クライアント。未連携・要再連携なら None。"""
    creds = auth.load_credentials(email)
    return GmailClient(creds, email) if creds else None


# ---- 画面 ----


@app.route("/")
def index():
    return render_template("index.html", connected=bool(auth.connected_accounts()))


@app.route("/settings")
def settings():
    return render_template(
        "settings.html",
        accounts=auth.account_statuses(),
        writable={e for e in config.ALLOWED_EMAILS if auth.can_modify(e)},
        error=session.pop("auth_error", None),
        notice=session.pop("auth_notice", None),
    )


# ---- Gmail 連携 ----


@app.route("/auth/start")
def auth_start():
    try:
        return redirect(auth.start_authorization(login_hint=request.args.get("email")))
    except auth.AuthError as e:
        session["auth_error"] = str(e)
        return redirect(url_for("settings"))


@app.route("/oauth2callback")
def oauth2callback():
    if request.args.get("error"):
        session["auth_error"] = "連携がキャンセルされました。"
        return redirect(url_for("settings"))
    try:
        email = auth.finish_authorization(request.args.get("state"), request.url)
    except auth.AuthError as e:
        session["auth_error"] = str(e)
        return redirect(url_for("settings"))
    except Exception:
        session["auth_error"] = "連携に失敗しました。もう一度お試しください。"
        return redirect(url_for("settings"))
    session["auth_notice"] = f"{email} を連携しました。"
    return redirect(url_for("settings"))


@app.route("/auth/disconnect", methods=["POST"])
def auth_disconnect():
    auth.disconnect(request.form.get("email", "").lower())
    return redirect(url_for("settings"))


# ---- API(画面の JavaScript から呼ぶ) ----


def _int_arg(name, default, low, high):
    try:
        value = int(request.args.get(name, default))
    except ValueError:
        value = default
    return max(low, min(high, value))


def _list_arg(name, max_items=20, max_len=100):
    """カンマ・読点・改行区切りの設定値をリストにする。"""
    raw = request.args.get(name, "")
    items = [x.strip() for x in raw.replace("、", ",").replace("\n", ",").split(",")]
    return [x[:max_len] for x in items if x][:max_items]


@app.route("/api/threads")
def api_threads():
    """連携済みの全アカウントからスレッドを取得する。失敗したアカウントは errors に入れて続行する。"""
    statuses = auth.account_statuses()
    if not any(s == "connected" for s in statuses.values()):
        return jsonify(error="Gmail と連携されていません。設定画面から連携してください。", code="not_connected"), 401
    days = _int_arg("days", config.DEFAULT_DAYS, 1, config.MAX_DAYS)
    max_threads = _int_arg("max", config.DEFAULT_MAX_THREADS, 1, config.MAX_THREADS_LIMIT)
    prefs = rules.Prefs(
        names=_list_arg("names"), ignore_to=_list_arg("ignore_to"), important=_list_arg("important")
    )

    threads, accounts, errors = [], [], []
    with _fetch_lock:
        for email, status in statuses.items():
            if status == "expired":
                errors.append({"account": email, "error": "連携の期限が切れました。設定画面から再連携してください。"})
                continue
            if status != "connected":
                continue
            client = _client(email)
            try:
                account_threads = client.list_threads(days=days, max_threads=max_threads)
                # 判定に使う本文は、削除候補以外の最新メッセージだけ読み込む(読み込み済みは再取得しない)
                needed = [t.last_message for t in account_threads if not rules.is_delete_candidate(t, prefs)]
                client.load_bodies(needed)
                client.prune_bodies(m.message_id for m in needed)
                threads.extend(account_threads)
                accounts.append(email)
                if client.failed_count:
                    errors.append({
                        "account": email,
                        "error": f"{client.failed_count} 件のメールを読み込めませんでした。少し待ってから再取得してください。",
                    })
            except GmailError as e:
                errors.append({"account": email, "error": str(e)})

    now = datetime.now(JST)
    threads.sort(key=lambda t: t.last_message.date, reverse=True)
    items = []
    for t in threads:
        manual, stale = actions.manual_status(t)
        item = to_dict(t)
        item["triage"] = rules.triage(t, now, prefs, manual=manual, manual_stale=stale)
        for m in item["messages"]:
            m.pop("body_text", None)  # 一覧には本文を含めない(詳細表示で取得する)
        items.append(item)
    return jsonify(
        accounts=accounts,
        writable=[a for a in accounts if auth.can_modify(a)],
        errors=errors,
        days=days,
        today=now.date().isoformat(),
        statuses=config.STATUS_LABELS,
        threads=items,
    )


@app.route("/api/threads/<account>/<thread_id>")
def api_thread(account, thread_id):
    account = account.lower()
    if account not in config.ALLOWED_EMAILS or not thread_id.isalnum():
        abort(400)
    client = _client(account)
    if client is None:
        return jsonify(error=f"{account} の連携が切れています。設定画面から再連携してください。", code="not_connected"), 401
    try:
        thread = client.get_thread(thread_id)
    except GmailError as e:
        return jsonify(error=str(e)), 502
    if thread is None:
        return jsonify(error="表示できるメールがありません。"), 404
    return jsonify(thread=to_dict(thread))


def _writable_client(account):
    """変更操作用のクライアント。権限がなければエラー応答を返す。"""
    account = (account or "").lower()
    if account not in config.ALLOWED_EMAILS:
        abort(400)
    client = _client(account)
    if client is None:
        return None, (jsonify(error=f"{account} の連携が切れています。設定画面から再連携してください。"), 401)
    if not auth.can_modify(account):
        return None, (jsonify(error="この操作の権限がありません。設定画面で「権限を追加」から連携し直してください。"), 403)
    return client, None


@app.route("/api/threads/<account>/<thread_id>/status", methods=["POST"])
def api_set_status(account, thread_id):
    """対応状況を手動で変更する(Gmail のラベルとして保存)。status が null なら自動判定に戻す。"""
    if not thread_id.isalnum():
        abort(400)
    status = (request.get_json(silent=True) or {}).get("status")
    if status is not None and status not in config.STATUS_LABELS:
        abort(400)
    client, error = _writable_client(account)
    if error:
        return error
    try:
        with _fetch_lock:
            actions.set_status(client, thread_id, status)
    except GmailError as e:
        return jsonify(error=str(e)), 502
    return jsonify(ok=True)


@app.route("/api/trash", methods=["POST"])
def api_trash():
    """スレッドをゴミ箱に移動する(複数可)。結果をスレッドごとに返す。"""
    targets = (request.get_json(silent=True) or {}).get("threads") or []
    if not isinstance(targets, list) or not 0 < len(targets) <= 100:
        abort(400)
    # 先に全件を検証してから実行する(途中で止まって一部だけ消える、を防ぐ)
    pairs = []
    for target in targets:
        if not isinstance(target, dict):
            abort(400)
        account = str(target.get("account", "")).lower()
        thread_id = str(target.get("thread_id", ""))
        if account not in config.ALLOWED_EMAILS or not thread_id.isalnum():
            abort(400)
        pairs.append((account, thread_id))

    results = []
    with _fetch_lock:
        for account, thread_id in pairs:
            client, error = _writable_client(account)
            if error:
                results.append({"account": account, "thread_id": thread_id, "error": error[0].json["error"]})
                continue
            try:
                actions.trash_thread(client, thread_id)
                results.append({"account": account, "thread_id": thread_id, "ok": True})
            except GmailError as e:
                results.append({"account": account, "thread_id": thread_id, "error": str(e)})
    return jsonify(results=results)


def _text(data, name, max_len):
    value = data.get(name) or ""
    if not isinstance(value, str) or len(value) > max_len:
        abort(400)
    return value


@app.route("/api/threads/<account>/<thread_id>/reply", methods=["POST"])
def api_reply(account, thread_id):
    """AI で返信文を作る(ボタンを押したときだけ呼ばれる)。送信・保存はしない。"""
    account = account.lower()
    if account not in config.ALLOWED_EMAILS or not thread_id.isalnum():
        abort(400)
    data = request.get_json(silent=True) or {}
    style = _text(data, "style", 20)
    if style not in ai_reply.STYLES and style != "custom":
        abort(400)
    client = _client(account)
    if client is None:
        return jsonify(error=f"{account} の連携が切れています。設定画面から再連携してください。"), 401
    try:
        thread = client.get_thread(thread_id)
        if thread is None:
            return jsonify(error="表示できるメールがありません。"), 404
        draft, tokens = ai_reply.generate_reply(
            thread,
            my_names=_split(_text(data, "names", 200)),
            style=style,
            custom_style=_text(data, "custom_style", 500),
            instruction=_text(data, "instruction", 1000),
            signature=_text(data, "signature", 1000),
        )
    except GmailError as e:
        return jsonify(error=str(e)), 502
    except AIError as e:
        return jsonify(error=str(e)), 502
    return jsonify(body=draft.body, questions=draft.questions, tokens=tokens, model=model_name())


@app.route("/api/threads/<account>/<thread_id>/draft", methods=["POST"])
def api_draft(account, thread_id):
    """返信文を Gmail の下書きとして保存する(送信はしない)。"""
    if not thread_id.isalnum():
        abort(400)
    body = _text(request.get_json(silent=True) or {}, "body", 20000)
    if not body.strip():
        return jsonify(error="本文が空です。"), 400
    client, error = _writable_client(account)
    if error:
        return error
    try:
        thread = client.get_thread(thread_id)
        if thread is None:
            return jsonify(error="表示できるメールがありません。"), 404
        to = drafts.save_reply_draft(client, thread, body)
    except GmailError as e:
        return jsonify(error=str(e)), 502
    return jsonify(ok=True, to=to, link=thread.link)


def _split(value):
    return [x.strip() for x in value.replace("、", ",").split(",") if x.strip()][:10]


if __name__ == "__main__":
    app.run(host=config.HOST, port=config.PORT, debug=False)
