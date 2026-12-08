"""Conta rodadas seguidas com erro e avisa quem cuida do bot.

Avisa uma vez quando as falhas seguidas chegam ao limite (padrão 2, como pede o
parecer técnico) e uma vez quando uma rodada volta a dar certo. No meio disso,
fica quieto: o laço tenta de novo a cada minuto, e um aviso por tentativa viraria
spam. O texto leva só o tipo do erro, nunca a mensagem (pode conter DSN e senha).
"""

from typing import Protocol


class Avisador(Protocol):
    def enviar(self, texto: str) -> bool: ...


class AlertaDeRodadas:
    def __init__(self, avisador: Avisador, limite: int = 2):
        if limite < 1:
            raise ValueError("o limite de falhas seguidas precisa ser 1 ou mais")
        self.avisador = avisador
        self.limite = limite
        self.falhas_seguidas = 0
        self.avisou = False

    def rodada_falhou(self, tipo_do_erro: str) -> None:
        self.falhas_seguidas += 1
        if self.falhas_seguidas == self.limite:
            # Se o envio falhar, avisou fica False e a volta não manda "voltou" sozinha.
            self.avisou = self.avisador.enviar(
                f"⚠️ Bufos Promo: {self.falhas_seguidas} rodadas seguidas do scraper falharam "
                f"(último erro: {tipo_do_erro}). O bot segue tentando a cada minuto."
            )

    def rodada_deu_certo(self) -> None:
        if self.avisou:
            self.avisador.enviar(
                f"✅ Bufos Promo: o scraper voltou a coletar depois de "
                f"{self.falhas_seguidas} rodada(s) com erro."
            )
        self.falhas_seguidas = 0
        self.avisou = False

    def coleta_interrompida(self) -> None:
        """O processo vai encerrar: sem isso, ninguém fica sabendo até o vigia externo."""
        self.avisador.enviar(
            "🛑 Bufos Promo: o scraper encerrou com erro e parou de coletar. "
            "Veja a janela do scraper e rode o iniciar-bot.ps1 de novo."
        )
