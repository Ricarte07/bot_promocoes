"""Aviso operacional pelo Telegram (bot parado, rodadas falhando).

Não é o canal das promoções: essas saem pelo notifier em Go. Aqui só vão
mensagens curtas para quem cuida do bot, num chat que pode ser outro
(TELEGRAM_ALERTA_CHAT_ID; sem ela, usa TELEGRAM_CHAT_ID).

Falhar ao avisar nunca derruba quem chamou: o erro vai para o log só com o
tipo, porque a mensagem do requests inclui a URL da API, que carrega o token.
"""

import logging
import os
from typing import Optional

import requests

logger = logging.getLogger(__name__)

API = "https://api.telegram.org/bot{token}/sendMessage"


class AvisoTelegram:
    def __init__(self, token: str, chat_id: str, sessao=None, timeout: float = 10):
        self.token = token
        self.chat_id = chat_id
        self.sessao = sessao or requests
        self.timeout = timeout

    def enviar(self, texto: str) -> bool:
        """Envia o texto; devolve False (sem levantar erro) se não conseguir."""
        try:
            resposta = self.sessao.post(
                API.format(token=self.token),
                json={"chat_id": self.chat_id, "text": texto, "disable_web_page_preview": True},
                timeout=self.timeout,
            )
            if resposta.status_code != 200:
                logger.error("Telegram recusou o aviso (HTTP %d)", resposta.status_code)
                return False
            return True
        except Exception as erro:
            logger.error("Não consegui enviar o aviso pelo Telegram (%s)", type(erro).__name__)
            return False


def aviso_do_ambiente(ambiente=os.environ) -> Optional[AvisoTelegram]:
    """Monta o aviso a partir das variáveis; None se faltar token ou chat."""
    token = (ambiente.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat = (ambiente.get("TELEGRAM_ALERTA_CHAT_ID") or ambiente.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat or token.startswith("coloque_") or chat.startswith("coloque_"):
        return None
    return AvisoTelegram(token, chat)
