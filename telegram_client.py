"""
Telegram Bot API client (sendMessage only).
"""

from __future__ import annotations

import logging

import requests

from config import HTTP_TIMEOUT_SECONDS

logger = logging.getLogger(__name__)


class TelegramClient:
    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        timeout: int = HTTP_TIMEOUT_SECONDS,
    ) -> None:
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.timeout = timeout
        self.base_url = f"https://api.telegram.org/bot{bot_token}"

    def send_message(self, text: str, parse_mode: str = "HTML") -> bool:
        """Returns True on success, False on any failure (already logged)."""
        url = f"{self.base_url}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        try:
            resp = requests.post(url, json=payload, timeout=self.timeout)
        except requests.RequestException as e:
            logger.error("Telegram request error: %s", e)
            return False

        if not resp.ok:
            logger.error(
                "Telegram send failed: status=%s body=%s",
                resp.status_code, resp.text,
            )
            return False
        return True
