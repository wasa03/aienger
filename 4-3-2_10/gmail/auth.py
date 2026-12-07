"""Google OAuth(ウェブアプリケーション型)でのログインとトークン管理。

複数アカウントに対応する。トークンはアカウントごとにサーバー側のファイル
(tokens/<メールアドレス>.json、権限 600、Git 管理外)にだけ保存し、ブラウザには渡さない。
"""

import json
import os
import secrets
import time
import urllib.parse
import urllib.request

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

import config

# 127.0.0.1 宛てのリダイレクトは http で受ける(Google はループバックアドレスのみ http を許可している)
os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")
# 権限を追加したときに、Google が返すスコープの並びが違ってもエラーにしない
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

_PENDING_TTL = 600  # 認証開始から 10 分以内に戻ってこなければ無効
_pending = {}  # state -> (code_verifier, 作成時刻)。サーバーのメモリだけに置く


class AuthError(Exception):
    pass


def _redirect_uri():
    return f"http://{config.HOST}:{config.PORT}/oauth2callback"


def _new_flow(state=None):
    if not os.path.exists(config.GOOGLE_CLIENT_SECRETS_FILE):
        raise AuthError(
            "OAuth クライアントの JSON が見つかりません。README の手順で "
            f"{config.GOOGLE_CLIENT_SECRETS_FILE} に保存してください。"
        )
    return Flow.from_client_secrets_file(
        config.GOOGLE_CLIENT_SECRETS_FILE,
        scopes=config.GMAIL_SCOPES,
        redirect_uri=_redirect_uri(),
        state=state,
    )


def start_authorization(login_hint=None):
    """Google の同意画面の URL を返す。"""
    _cleanup_pending()
    state = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)  # PKCE
    flow = _new_flow(state=state)
    flow.code_verifier = code_verifier
    url, _ = flow.authorization_url(
        access_type="offline",  # リフレッシュトークンを受け取る
        prompt="consent select_account",
        login_hint=login_hint if login_hint in config.ALLOWED_EMAILS else None,
    )
    _pending[state] = (code_verifier, time.time())
    return url


def finish_authorization(state, authorization_response):
    """Google から戻ってきたときの処理。許可されたアカウントならトークンを保存する。"""
    entry = _pending.pop(state or "", None)
    if entry is None or time.time() - entry[1] > _PENDING_TTL:
        raise AuthError("認証の有効期限が切れたか、不正なリクエストです。もう一度連携してください。")

    flow = _new_flow(state=state)
    flow.code_verifier = entry[0]
    flow.fetch_token(authorization_response=authorization_response)
    creds = flow.credentials

    email = _fetch_email(creds).lower()
    if email not in config.ALLOWED_EMAILS:
        _revoke(creds)
        raise AuthError(f"{email} は許可されていないアカウントです。.env の ALLOWED_EMAILS に追加してください。")
    if not creds.refresh_token:
        raise AuthError("リフレッシュトークンを受け取れませんでした。もう一度連携してください。")

    _save(email, creds)
    return email


def account_statuses():
    """許可されたアドレスごとの連携状態。"connected" / "expired"(要再連携)/ "not_connected"。"""
    statuses = {}
    for email in config.ALLOWED_EMAILS:
        if not os.path.exists(_token_path(email)):
            statuses[email] = "not_connected"
        else:
            statuses[email] = "connected" if load_credentials(email) else "expired"
    return statuses


def connected_accounts():
    return [e for e, s in account_statuses().items() if s == "connected"]


def can_modify(email):
    """ラベル変更・ゴミ箱移動の権限があるか(古い連携は読み取りのみ)。"""
    creds = load_credentials(email)
    return bool(creds and config.SCOPE_MODIFY in (creds.scopes or []))


def load_credentials(email):
    """保存済みのトークンを読み込む。期限切れなら更新する。使えなければ None。"""
    if email not in config.ALLOWED_EMAILS or not os.path.exists(_token_path(email)):
        return None
    try:
        creds = Credentials.from_authorized_user_file(_token_path(email))
    except (ValueError, json.JSONDecodeError):
        return None
    if config.SCOPE_READ not in (creds.scopes or []) and config.SCOPE_MODIFY not in (creds.scopes or []):
        return None  # 読み取り権限すらない
    if not creds.valid:
        try:
            creds.refresh(Request())
        except RefreshError:
            return None  # テストモードの 7 日失効や、連携解除済みなど
        _save(email, creds)
    return creds


def disconnect(email):
    """連携を解除する(Google 側のトークンも取り消す)。"""
    path = _token_path(email)
    if email in config.ALLOWED_EMAILS and os.path.exists(path):
        try:
            _revoke(Credentials.from_authorized_user_file(path))
        except (ValueError, json.JSONDecodeError):
            pass
        os.remove(path)


def _fetch_email(creds):
    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    return service.users().getProfile(userId="me").execute()["emailAddress"]


def _token_path(email):
    # email は ALLOWED_EMAILS に含まれるものだけが渡ってくる(パスに使っても安全)
    return os.path.join(config.TOKENS_DIR, f"{email}.json")


def _save(email, creds):
    os.makedirs(config.TOKENS_DIR, mode=0o700, exist_ok=True)
    # 他のユーザーから読めないよう、最初から権限 600 で作る
    fd = os.open(_token_path(email), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(creds.to_json())


def _revoke(creds):
    token = creds.refresh_token or creds.token
    if not token:
        return
    data = urllib.parse.urlencode({"token": token}).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/revoke", data=data)
    try:
        urllib.request.urlopen(req, timeout=10)
    except OSError:
        pass  # 取り消しに失敗しても、ローカルのトークンは消す


def _cleanup_pending():
    now = time.time()
    for key in [k for k, (_, t) in _pending.items() if now - t > _PENDING_TTL]:
        _pending.pop(key, None)
