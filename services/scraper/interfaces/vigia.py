"""Vigia externo: avisa no Telegram quando o bot passa tempo demais sem coletar.

O scraper não consegue avisar que parou se o notebook desligou ou a janela foi
fechada. Este vigia roda FORA da máquina do bot (GitHub Actions, a cada 30 min:
.github/workflows/vigia.yml), lê a hora da última coleta no banco com o usuário
só-leitura vigia_leitura e avisa quando ela fica velha.

Não guarda estado entre execuções. Avisa quando o atraso acaba de passar do
limite e, se continuar parado, de novo a cada VIGIA_LEMBRETE_HORAS:

    atraso >= limite  e  (atraso - limite) % lembrete < janela

com a janela igual ao intervalo entre execuções. Se o GitHub atrasar ou pular
uma execução, no pior caso um aviso sai repetido ou fica para o próximo lembrete.

Variáveis:
    VIGIA_DATABASE_URL     DSN só-leitura (vigia_leitura, sql/007); sem ela, PANEL_DATABASE_URL
    DATABASE_CA            conteúdo do certificado do Supabase (como na Vercel), opcional
                           se a DSN já tiver sslrootcert com um caminho válido
    TELEGRAM_BOT_TOKEN     e TELEGRAM_ALERTA_CHAT_ID (ou TELEGRAM_CHAT_ID)
    VIGIA_LIMITE_MINUTOS   atraso que conta como parado (padrão 90)
    VIGIA_JANELA_MINUTOS   intervalo entre execuções do vigia (padrão 30)
    VIGIA_LEMBRETE_HORAS   repetição do aviso enquanto seguir parado (padrão 6)

Uso:  python -m interfaces.vigia            # confere e avisa se precisar
      python -m interfaces.vigia --teste    # manda uma mensagem de teste com o atraso atual

Código de saída 1 quando não consegue ler o banco ou avisar: o GitHub manda
e-mail ao dono do repositório quando uma execução agendada falha.
"""

import argparse
import logging
import os
import sys
import tempfile
from datetime import timedelta
from typing import Optional

from psycopg.conninfo import conninfo_to_dict, make_conninfo

from infrastructure.mensageria.telegram import aviso_do_ambiente
from infrastructure.persistencia.postgres import conectar

logger = logging.getLogger(__name__)

CONSULTA = "SELECT max(atualizada_em) AS ultima, now() - max(atualizada_em) AS atraso FROM public.ofertas"


def deve_avisar(atraso: timedelta, limite: timedelta, janela: timedelta, lembrete: timedelta) -> bool:
    if atraso < limite:
        return False
    return (atraso - limite) % lembrete < janela


def descrever(atraso: timedelta) -> str:
    minutos = int(atraso.total_seconds() // 60)
    if minutos < 60:
        return f"{minutos} min"
    horas, minutos = divmod(minutos, 60)
    if horas < 48:
        return f"{horas}h{minutos:02d}"
    return f"{horas // 24} dias e {horas % 24}h"


def mensagem(atraso: Optional[timedelta]) -> str:
    if atraso is None:
        return "🛑 Bufos Promo: o banco não tem nenhuma coleta registrada."
    return (
        f"🛑 Bufos Promo: o bot está há {descrever(atraso)} sem coletar.\n"
        "Confira se o notebook está ligado e se as janelas do scraper e do notifier "
        "estão abertas; para religar, rode o iniciar-bot.ps1."
    )


def dsn_com_certificado(dsn: str, conteudo_ca: str) -> str:
    """Grava o certificado (vindo de um segredo) num arquivo e aponta a DSN para ele."""
    if not conteudo_ca.strip():
        return dsn
    arquivo = tempfile.NamedTemporaryFile("w", suffix=".crt", delete=False, encoding="utf-8")
    with arquivo:
        arquivo.write(conteudo_ca.replace("\\n", "\n"))
    parametros = conninfo_to_dict(dsn)
    parametros["sslrootcert"] = arquivo.name
    parametros.setdefault("sslmode", "verify-full")
    return make_conninfo(**parametros)


def ler_atraso(dsn: str) -> Optional[timedelta]:
    with conectar(dsn) as conexao:
        linha = conexao.execute(CONSULTA).fetchone()
    return linha["atraso"]


def minutos(ambiente, nome: str, padrao: float) -> timedelta:
    return timedelta(minutes=float(ambiente.get(nome) or padrao))


def main(argumentos=None, ambiente=os.environ) -> int:
    parser = argparse.ArgumentParser(description="Avisa no Telegram quando o bot para de coletar")
    parser.add_argument("--teste", action="store_true", help="manda uma mensagem de teste")
    opcoes = parser.parse_args(argumentos)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    aviso = aviso_do_ambiente(ambiente)
    dsn = ambiente.get("VIGIA_DATABASE_URL") or ambiente.get("PANEL_DATABASE_URL") or ""
    if aviso is None or not dsn:
        logger.error("Faltam variáveis: VIGIA_DATABASE_URL (ou PANEL_DATABASE_URL), "
                     "TELEGRAM_BOT_TOKEN e TELEGRAM_ALERTA_CHAT_ID (ou TELEGRAM_CHAT_ID)")
        return 1

    try:
        atraso = ler_atraso(dsn_com_certificado(dsn, ambiente.get("DATABASE_CA") or ""))
    except Exception as erro:
        # conectar() já troca a mensagem do driver por uma sem DSN; aqui só o tipo.
        logger.error("Não consegui ler a última coleta (%s)", type(erro).__name__)
        return 1

    if opcoes.teste:
        texto = ("🧪 Bufos Promo: teste do vigia. Última coleta há "
                 f"{descrever(atraso) if atraso is not None else '— (sem coletas)'}.")
        return 0 if aviso.enviar(texto) else 1

    limite = minutos(ambiente, "VIGIA_LIMITE_MINUTOS", 90)
    janela = minutos(ambiente, "VIGIA_JANELA_MINUTOS", 30)
    lembrete = timedelta(hours=float(ambiente.get("VIGIA_LEMBRETE_HORAS") or 6))
    logger.info("Última coleta há %s (limite %s)", descrever(atraso) if atraso else "—", descrever(limite))

    if atraso is not None and not deve_avisar(atraso, limite, janela, lembrete):
        return 0
    return 0 if aviso.enviar(mensagem(atraso)) else 1


if __name__ == "__main__":
    sys.exit(main())
