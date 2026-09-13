"""Avisos por Telegram.

Lidarr no notifica las importaciones manuales (solo las que vienen de un
cliente de descarga), asi que las manda el panel."""

import requests

from config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID


def notify_telegram(text: str) -> None:
    """Aviso best-effort: si falla no debe romper la accion que lo dispara."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            data={"chat_id": TELEGRAM_CHAT_ID, "text": text[:3500]},
            timeout=10,
        )
    except Exception:  # noqa: BLE001
        pass
