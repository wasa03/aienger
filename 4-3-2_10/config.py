"""設定値(環境変数と定数)をまとめる。"""

import os

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

HOST = "127.0.0.1"  # 自分の Mac からしか開けないようにする
PORT = int(os.environ.get("PORT", "5070"))

GOOGLE_CLIENT_SECRETS_FILE = os.path.join(
    BASE_DIR,
    os.environ.get("GOOGLE_CLIENT_SECRETS_FILE", "../_json/credentials_unified_inbox.json"),
)
# アカウントごとのトークン(tokens/<メールアドレス>.json、権限 600、Git 管理外)
TOKENS_DIR = os.path.join(BASE_DIR, "tokens")
# 連携を許可するアドレス(カンマ区切り)。ここにないアカウントは連携できない
ALLOWED_EMAILS = [
    e.strip().lower()
    for e in os.environ.get("ALLOWED_EMAILS", os.environ.get("ALLOWED_EMAIL", "")).split(",")
    if e.strip()
]
FLASK_SECRET_KEY = os.environ.get("FLASK_SECRET_KEY", "")

# Gmail API の権限。STEP ごとに必要なものだけ足す。STEP 4 で gmail.compose(下書き)を追加する予定。
SCOPE_READ = "https://www.googleapis.com/auth/gmail.readonly"
SCOPE_MODIFY = "https://www.googleapis.com/auth/gmail.modify"  # ラベルの変更・ゴミ箱への移動
GMAIL_SCOPES = [SCOPE_READ, SCOPE_MODIFY]

# メール取得の既定値と上限
DEFAULT_DAYS = 7
MAX_DAYS = 90
DEFAULT_MAX_THREADS = 50
MAX_THREADS_LIMIT = 200

# アプリが管理する Gmail ラベル(STEP 3 で作成・付与する)
LABEL_ROOT = "AIメール管理"
MANAGED_LABELS = [
    "要返信",
    "要確認・対応",
    "相手の返信待ち",
    "期限あり",
    "対応済み",
    "保管推奨",
    "削除候補",
    "判定保留",
]
# 取得期間より古くても取得する(=まだ対応が終わっていない)ラベル
OPEN_LABELS = ["要返信", "要確認・対応", "相手の返信待ち", "期限あり", "判定保留"]
# 画面から手動で設定できる対応状況(同時に付けるのは 1 つだけ)
STATUS_LABELS = ["要返信", "要確認・対応", "相手の返信待ち", "対応済み", "削除候補"]


def managed_label_name(short_name):
    return f"{LABEL_ROOT}/{short_name}"
