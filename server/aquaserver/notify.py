"""Optional Telegram messages for alerts.

Every alert message is written to the server log. If a Telegram bot token and
chat ids are set in config.toml, it is also sent to Telegram.

Sending happens in a background thread, so a slow or blocked network never
delays the MQTT thread, and any error is logged and ignored: Telegram being
down must never stop the server.
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.parse
import urllib.request
from typing import Callable

from .config import TelegramConfig

log = logging.getLogger("aquaserver.notify")


class Notifier:
    def __init__(
        self,
        cfg: TelegramConfig,
        send: Callable[[str, str], None] | None = None,
        background: bool = True,
    ) -> None:
        self.cfg = cfg
        self._send = send or self._send_telegram
        self._background = background

    def notify(self, text: str, escalation: bool = False) -> None:
        log.info("Alert message: %s", text)
        chats = list(self.cfg.chat_ids)
        if escalation:
            chats += list(self.cfg.escalation_chat_ids)
        if not self.cfg.bot_token or not chats:
            return
        for chat in dict.fromkeys(chats):  # each chat once, in order
            if self._background:
                threading.Thread(target=self._safe_send, args=(chat, text), daemon=True).start()
            else:
                self._safe_send(chat, text)

    def _safe_send(self, chat: str, text: str) -> None:
        try:
            self._send(chat, text)
        except Exception as exc:  # noqa: BLE001 (any failure is only logged)
            log.error("Telegram message to chat %s failed: %s", chat, exc)

    def _send_telegram(self, chat: str, text: str) -> None:
        # Outbound HTTPS request to Telegram: works from behind any router.
        url = f"https://api.telegram.org/bot{self.cfg.bot_token}/sendMessage"
        data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=10) as resp:
            body = json.loads(resp.read())
        if not body.get("ok"):
            raise RuntimeError(body.get("description", "Telegram refused the message"))
