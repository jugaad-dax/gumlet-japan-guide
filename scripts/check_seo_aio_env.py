#!/usr/bin/env python3
"""Fail fast on Actions configuration without printing credentials or values."""
from __future__ import annotations

import argparse
import json
import os
import sys

from seo_aio_optimizer import OptimizerError, gemini_model_candidates, gemini_settings, gsc_property


def validate_environment(mode: str = "optimize") -> None:
    names = ("GEMINI_API_KEY",) if mode == "probe" else (
        "GCP_SA_KEY", "GSC_SITE_URL", "GA4_PROPERTY_ID", "GEMINI_API_KEY")
    missing = [name for name in names if not os.getenv(name, "").strip()]
    if missing:
        raise OptimizerError("必要なGitHub Secretが空または未設定です: " + ", ".join(missing))
    if mode == "probe":
        return
    prop = os.environ["GA4_PROPERTY_ID"].strip().removeprefix("properties/").strip()
    if not prop.isascii() or not prop.isdigit():
        raise OptimizerError("GA4_PROPERTY_IDは数値のプロパティIDが必要です（値は非表示）")
    gsc_property(os.environ["GSC_SITE_URL"])
    try:
        info = json.loads(os.environ["GCP_SA_KEY"])
        required = ("project_id", "client_email", "private_key", "token_uri")
        if (not isinstance(info, dict) or info.get("type") != "service_account"
                or any(not isinstance(info.get(k), str) or not info[k].strip() for k in required)):
            raise ValueError()
        # This validates the private-key format locally; it makes no API request.
        from google.oauth2 import service_account
        service_account.Credentials.from_service_account_info(info)
    except Exception:
        raise OptimizerError("GCP_SA_KEYは有効なサービスアカウントJSON全体が必要です（値は非表示）") from None
    vertexai, primary = gemini_settings()
    gemini_model_candidates(vertexai, primary)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("optimize", "probe"), default="optimize")
    args = parser.parse_args()
    try:
        validate_environment(args.mode)
    except OptimizerError as exc:
        print("::error::" + str(exc), file=sys.stderr)
        return 1
    except Exception:
        print("::error::環境変数チェックに失敗しました。値・生エラーは非表示です", file=sys.stderr)
        return 1
    print("必要な環境変数・形式チェック: PASS（値は非表示）", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
