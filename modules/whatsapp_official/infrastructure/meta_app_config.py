"""Configuração do app Meta da InterasisAI (EDI-133) — Infrastructure layer.

`app_id` e `config_id` são públicos (vão para o SDK do Facebook no front);
`app_secret` e `verify_token` nunca saem do backend.
"""
import os
from dataclasses import dataclass

DEFAULT_GRAPH_API_VERSION = "v23.0"


class MetaAppNotConfiguredError(Exception):
    pass


@dataclass(frozen=True)
class MetaAppConfig:
    app_id: str
    app_secret: str
    config_id: str
    graph_api_version: str
    webhook_verify_token: str


def load_meta_app_config() -> MetaAppConfig:
    config = MetaAppConfig(
        app_id=os.getenv("META_APP_ID", ""),
        app_secret=os.getenv("META_APP_SECRET", ""),
        config_id=os.getenv("META_EMBEDDED_SIGNUP_CONFIG_ID", ""),
        graph_api_version=os.getenv("META_GRAPH_API_VERSION", DEFAULT_GRAPH_API_VERSION),
        webhook_verify_token=os.getenv("META_WEBHOOK_VERIFY_TOKEN", ""),
    )
    if not (config.app_id and config.app_secret and config.config_id):
        raise MetaAppNotConfiguredError(
            "META_APP_ID, META_APP_SECRET e META_EMBEDDED_SIGNUP_CONFIG_ID são obrigatórios."
        )
    return config
