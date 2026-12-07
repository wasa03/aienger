"""OpenAI API の呼び出し(共通部分)。

- API キーはサーバー側(.env)だけで扱う
- store=False で送り、OpenAI 側にやり取りを保存させない
- メール本文はログに出さない
"""

import os

import openai

DEFAULT_MODEL = "gpt-5.4-mini"


class AIError(Exception):
    pass


def model_name():
    return os.environ.get("OPENAI_MODEL", "").strip() or DEFAULT_MODEL


def parse(instructions, user_input, schema, max_output_tokens=4000):
    """構造化された出力(pydantic モデル)を受け取る。(結果, 使用トークン数) を返す。"""
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise AIError(".env の OPENAI_API_KEY が未設定です。")
    client = openai.OpenAI(api_key=key, timeout=90, max_retries=2)
    try:
        res = client.responses.parse(
            model=model_name(),
            instructions=instructions,
            input=user_input,
            text_format=schema,
            reasoning={"effort": "low"},
            max_output_tokens=max_output_tokens,
            store=False,
        )
    except openai.AuthenticationError:
        raise AIError("OpenAI の API キーが正しくありません。.env を確認してください。")
    except openai.RateLimitError as e:
        if "credit" in str(e).lower() or "quota" in str(e).lower():
            raise AIError("OpenAI の残高がありません。Billing 画面でチャージしてください。")
        raise AIError("OpenAI の利用制限に達しました。少し待ってからもう一度お試しください。")
    except openai.APIConnectionError:
        raise AIError("OpenAI に接続できませんでした。ネットワークを確認してください。")
    except openai.APIError as e:
        raise AIError(f"OpenAI でエラーが発生しました({getattr(e, 'status_code', '') or type(e).__name__})。")

    if res.output_parsed is None:
        raise AIError("AI の応答を読み取れませんでした。もう一度お試しください。")
    usage = getattr(res, "usage", None)
    tokens = {
        "input": getattr(usage, "input_tokens", 0) or 0,
        "output": getattr(usage, "output_tokens", 0) or 0,
    }
    return res.output_parsed, tokens
