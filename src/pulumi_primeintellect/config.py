from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

import pulumi

DEFAULT_BASE_URL = "https://api.primeintellect.ai/api/v1"


def _env(key: str) -> Optional[str]:
    v = os.getenv(key)
    return v.strip() if v and v.strip() else None


def default_api_key() -> pulumi.Output[str]:
    '''
    Resolve the Prime Intellect API key as a Pulumi secret Output.

    Priority:
      1) Pulumi config: primeintellect:apiKey  (secret)
      2) env: PRIMEINTELLECT_API_KEY
      3) env: PRIME_API_KEY  (matches official `prime` CLI)
    '''
    cfg = pulumi.Config("primeintellect")
    secret_cfg = cfg.get_secret("apiKey")
    if secret_cfg is not None:
        return secret_cfg

    env_key = _env("PRIMEINTELLECT_API_KEY") or _env("PRIME_API_KEY")
    if env_key is not None:
        return pulumi.secret(env_key)

    raise pulumi.RunError(
        "Prime Intellect API key missing. Set Pulumi config 'primeintellect:apiKey' "
        "(recommended; use --secret) or export PRIMEINTELLECT_API_KEY / PRIME_API_KEY."
    )


def default_base_url() -> str:
    '''
    Override the base URL via env var PRIMEINTELLECT_BASE_URL if desired.
    '''
    return _env("PRIMEINTELLECT_BASE_URL") or DEFAULT_BASE_URL


@dataclass(frozen=True)
class PrimeIntellectConfig:
    '''
    Small helper you can pass around to keep your Pulumi program tidy.
    '''
    api_key: pulumi.Input[str]
    base_url: pulumi.Input[str] = DEFAULT_BASE_URL

    @staticmethod
    def from_env_and_pulumi_config() -> "PrimeIntellectConfig":
        return PrimeIntellectConfig(api_key=default_api_key(), base_url=default_base_url())
