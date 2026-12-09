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

Com a fila no Postgres, confere também o notifier: se o aviso mais antigo ainda
não enviado de eventos_pendentes espera há mais de VIGIA_FILA_LIMITE_MINUTOS, o
notifier parou (ou não consegue mandar). A regra de aviso e lembrete é a mesma.
Isso precisa do sql/009_vigia_le_fila.sql; sem ele, só a coleta é conferida.

Variáveis:
    VIGIA_DATABASE_URL     DSN só-leitura (vigia_leitura, sql/007 e sql/009); sem ela, PANEL_DATABASE_URL
    DATABASE_CA            conteúdo do certificado do Supabase (como na Vercel), opcional
                           se a DSN já tiver sslrootcert com um caminho válido
    TELEGRAM_BOT_TOKEN     e TELEGRAM_ALERTA_CHAT_ID (ou TELEGRAM_CHAT_ID)
    VIGIA_LIMITE_MINUTOS   atraso que conta como parado (padrão 90)
    VIGIA_FILA_LIMITE_MINUTOS  espera de um aviso na fila que conta como notifier parado (padrão 30)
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

from psycopg import errors as erros_pg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from infrastructure.mensageria.telegram import aviso_do_ambiente
from infrastructure.persistencia.postgres import conectar

logger = logging.getLogger(__name__)

CONSULTA = "SELECT max(atualizada_em) AS ultima, now() - max(atualizada_em) AS atraso FROM public.ofertas"
# Só criado_em e enviado_em: são as colunas que o vigia_leitura pode ver (sql/009).
CONSULTA_FILA = ("SELECT count(*) AS na_fila, now() - min(criado_em) AS espera "
                 "FROM public.eventos_pendentes WHERE enviado_em IS NULL")


class FilaSemPermissao(Exception):
    """O vigia_leitura ainda não recebeu o sql/009_vigia_le_fila.sql."""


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


def mensagem_fila(na_fila: int, espera: timedelta) -> str:
    return (
        f"📭 Bufos Promo: {na_fila} promoção(ões) na fila, a mais antiga esperando há "
        f"{descrever(espera)} para ir ao Telegram.\n"
        "A coleta segue, mas o notifier não está mandando: confira se a janela dele está "
        "aberta e o erro no log (NOTIFIER_DATABASE_URL, Telegram); para religar, rode o "
        "iniciar-bot.ps1."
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


def ler_fila(dsn: str) -> tuple[int, Optional[timedelta]]:
    """Quantos avisos esperam o notifier e há quanto tempo espera o mais antigo."""
    with conectar(dsn) as conexao:
        try:
            linha = conexao.execute(CONSULTA_FILA).fetchone()
        except erros_pg.InsufficientPrivilege as erro:
            raise FilaSemPermissao() from erro
    return linha["na_fila"], linha["espera"]


def conferir_fila(dsn: str, ambiente, aviso, janela: timedelta, lembrete: timedelta) -> int:
    """Avisa quando o notifier não tira avisos da fila. Devolve o código de saída."""
    try:
        na_fila, espera = ler_fila(dsn)
    except FilaSemPermissao:
        # Banco sem o sql/009: o vigia continua útil para a coleta, não falha por isso.
        logger.warning("Sem permissão para ler a fila de avisos; rode sql/009_vigia_le_fila.sql")
        return 0
    except Exception as erro:
        logger.error("Não consegui ler a fila de avisos (%s)", type(erro).__name__)
        return 1

    limite = minutos(ambiente, "VIGIA_FILA_LIMITE_MINUTOS", 30)
    logger.info("Fila de avisos: %d esperando, o mais antigo há %s (limite %s)",
                na_fila, descrever(espera) if espera else "—", descrever(limite))
    if espera is None or not deve_avisar(espera, limite, janela, lembrete):
        return 0
    return 0 if aviso.enviar(mensagem_fila(na_fila, espera)) else 1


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
        dsn = dsn_com_certificado(dsn, ambiente.get("DATABASE_CA") or "")
        atraso = ler_atraso(dsn)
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

    codigo = 0
    if atraso is None or deve_avisar(atraso, limite, janela, lembrete):
        codigo = 0 if aviso.enviar(mensagem(atraso)) else 1
    return max(codigo, conferir_fila(dsn, ambiente, aviso, janela, lembrete))


if __name__ == "__main__":
    sys.exit(main())
