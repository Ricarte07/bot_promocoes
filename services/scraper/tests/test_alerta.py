"""Alerta de bot parado: rodadas seguidas com erro (scraper) e vigia externo."""

from datetime import timedelta

import pytest

from application.alerta_rodadas import AlertaDeRodadas
from infrastructure.mensageria.telegram import AvisoTelegram, aviso_do_ambiente
from interfaces.agendador import executar_em_laco, montar_alerta
from interfaces import vigia


class AvisadorFalso:
    def __init__(self, consegue=True):
        self.mensagens = []
        self.consegue = consegue

    def enviar(self, texto):
        self.mensagens.append(texto)
        return self.consegue


class Parar(Exception):
    pass


# --- AlertaDeRodadas ---------------------------------------------------------


def test_avisa_uma_vez_ao_chegar_no_limite_e_nao_repete_a_cada_tentativa():
    avisador = AvisadorFalso()
    alerta = AlertaDeRodadas(avisador, limite=2)

    alerta.rodada_falhou("OperationalError")
    assert avisador.mensagens == []
    for _ in range(5):
        alerta.rodada_falhou("OperationalError")

    assert len(avisador.mensagens) == 1
    assert "2 rodadas seguidas" in avisador.mensagens[0]
    assert "OperationalError" in avisador.mensagens[0]


def test_avisa_a_volta_so_se_tinha_avisado_a_falha():
    avisador = AvisadorFalso()
    alerta = AlertaDeRodadas(avisador, limite=2)

    alerta.rodada_falhou("X")
    alerta.rodada_deu_certo()          # uma falha isolada: nada a dizer
    assert avisador.mensagens == []

    alerta.rodada_falhou("X")
    alerta.rodada_falhou("X")
    alerta.rodada_falhou("X")
    alerta.rodada_deu_certo()
    assert len(avisador.mensagens) == 2
    assert "voltou" in avisador.mensagens[1]
    assert "3 rodada(s)" in avisador.mensagens[1]

    alerta.rodada_deu_certo()          # já normalizado: silêncio
    assert len(avisador.mensagens) == 2


def test_se_o_aviso_de_falha_nao_saiu_nao_manda_a_volta():
    avisador = AvisadorFalso(consegue=False)
    alerta = AlertaDeRodadas(avisador, limite=1)

    alerta.rodada_falhou("X")
    alerta.rodada_deu_certo()

    assert len(avisador.mensagens) == 1


def test_limite_invalido():
    with pytest.raises(ValueError):
        AlertaDeRodadas(AvisadorFalso(), limite=0)


def test_laco_repassa_falhas_e_sucessos_ao_alerta():
    resultados = iter([RuntimeError("postgresql://u:senha-secreta@h/b"), RuntimeError("x"), 3])

    def rodada():
        r = next(resultados)
        if isinstance(r, Exception):
            raise r
        return r

    esperas = []

    def esperar(s):
        esperas.append(s)
        if len(esperas) == 3:
            raise Parar()

    avisador = AvisadorFalso()
    with pytest.raises(Parar):
        executar_em_laco(rodada, 900, esperar=esperar, alerta=AlertaDeRodadas(avisador))

    assert len(avisador.mensagens) == 2
    assert "RuntimeError" in avisador.mensagens[0]
    assert all("senha-secreta" not in m for m in avisador.mensagens)


# --- montagem pelo ambiente --------------------------------------------------


def test_sem_token_o_alerta_fica_desligado():
    assert montar_alerta({}) is None
    assert montar_alerta({"TELEGRAM_BOT_TOKEN": "coloque_o_token_do_botfather",
                          "TELEGRAM_CHAT_ID": "1"}) is None


def test_alerta_pode_ser_desligado_e_usa_o_limite_do_ambiente():
    ambiente = {"TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "42"}
    assert montar_alerta({**ambiente, "ALERTA_TELEGRAM": "0"}) is None
    alerta = montar_alerta({**ambiente, "ALERTA_FALHAS_SEGUIDAS": "3"})
    assert alerta.limite == 3


def test_chat_de_alerta_tem_prioridade_sobre_o_das_promocoes():
    aviso = aviso_do_ambiente({"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "promos",
                               "TELEGRAM_ALERTA_CHAT_ID": "equipe"})
    assert aviso.chat_id == "equipe"


# --- AvisoTelegram -----------------------------------------------------------


class Resposta:
    def __init__(self, status):
        self.status_code = status


class SessaoFalsa:
    def __init__(self, resultado):
        self.resultado = resultado
        self.chamadas = []

    def post(self, url, json, timeout):
        self.chamadas.append((url, json))
        if isinstance(self.resultado, Exception):
            raise self.resultado
        return Resposta(self.resultado)


def test_envia_para_a_api_do_telegram():
    sessao = SessaoFalsa(200)
    assert AvisoTelegram("123:abc", "42", sessao=sessao).enviar("oi") is True
    url, corpo = sessao.chamadas[0]
    assert url == "https://api.telegram.org/bot123:abc/sendMessage"
    assert corpo["chat_id"] == "42" and corpo["text"] == "oi"


def test_falha_no_envio_nao_levanta_nem_vaza_o_token(caplog):
    sessao = SessaoFalsa(ConnectionError("https://api.telegram.org/bot123:segredo/sendMessage"))
    assert AvisoTelegram("123:segredo", "42", sessao=sessao).enviar("oi") is False
    assert "segredo" not in caplog.text

    assert AvisoTelegram("t", "42", sessao=SessaoFalsa(403)).enviar("oi") is False


# --- vigia -------------------------------------------------------------------

M = lambda n: timedelta(minutes=n)  # noqa: E731


@pytest.mark.parametrize("atraso,esperado", [
    (M(20), False),       # bot em dia
    (M(89), False),
    (M(90), True),        # acabou de passar do limite
    (M(119), True),
    (M(120), False),      # já avisou na execução anterior
    (M(90 + 300), False),
    (M(90 + 360), True),  # lembrete 6h depois
    (M(90 + 375), True),
    (M(90 + 390), False),
])
def test_deve_avisar_no_limite_e_a_cada_lembrete(atraso, esperado):
    assert vigia.deve_avisar(atraso, M(90), M(30), timedelta(hours=6)) is esperado


def test_descrever_atraso():
    assert vigia.descrever(M(45)) == "45 min"
    assert vigia.descrever(M(125)) == "2h05"
    assert vigia.descrever(timedelta(days=3, hours=4)) == "3 dias e 4h"


def test_certificado_vai_para_arquivo_e_entra_na_dsn():
    dsn = vigia.dsn_com_certificado(
        "postgresql://u:p@host.exemplo:5432/postgres?sslmode=verify-full",
        "-----BEGIN CERTIFICATE-----\\nABC\\n-----END CERTIFICATE-----",
    )
    from psycopg.conninfo import conninfo_to_dict
    parametros = conninfo_to_dict(dsn)
    conteudo = open(parametros["sslrootcert"], encoding="utf-8").read()
    assert conteudo.splitlines()[1] == "ABC"
    assert parametros["password"] == "p"


def ambiente_vigia(**extra):
    return {"VIGIA_DATABASE_URL": "postgresql://u:p@h/db", "TELEGRAM_BOT_TOKEN": "t",
            "TELEGRAM_CHAT_ID": "42", **extra}


def rodar_vigia(monkeypatch, atraso, argumentos=(), fila=(0, None), **extra):
    avisador = AvisadorFalso()
    monkeypatch.setattr(vigia, "aviso_do_ambiente", lambda _: avisador)
    if isinstance(fila, Exception):
        def falha_fila(_):
            raise fila
        monkeypatch.setattr(vigia, "ler_fila", falha_fila)
    else:
        monkeypatch.setattr(vigia, "ler_fila", lambda _: fila)
    if isinstance(atraso, Exception):
        def falha(_):
            raise atraso
        monkeypatch.setattr(vigia, "ler_atraso", falha)
    else:
        monkeypatch.setattr(vigia, "ler_atraso", lambda _: atraso)
    codigo = vigia.main(list(argumentos), ambiente_vigia(**extra))
    return codigo, avisador.mensagens


def test_vigia_quieto_com_bot_em_dia(monkeypatch):
    assert rodar_vigia(monkeypatch, M(10)) == (0, [])


def test_vigia_avisa_bot_parado(monkeypatch):
    codigo, mensagens = rodar_vigia(monkeypatch, timedelta(days=3))
    # 3 dias = 4320 min; (4320 - 90) % 360 = 270: fora da janela, sem lembrete agora.
    assert (codigo, mensagens) == (0, [])
    codigo, mensagens = rodar_vigia(monkeypatch, M(100))
    assert codigo == 0 and "1h40 sem coletar" in mensagens[0]


def test_vigia_respeita_limite_do_ambiente(monkeypatch):
    assert rodar_vigia(monkeypatch, M(100), VIGIA_LIMITE_MINUTOS="180") == (0, [])


def test_vigia_teste_sempre_manda(monkeypatch):
    codigo, mensagens = rodar_vigia(monkeypatch, M(5), ["--teste"])
    assert codigo == 0 and "teste do vigia" in mensagens[0]


def test_vigia_falha_ao_ler_o_banco_sai_com_erro_sem_vazar(monkeypatch, caplog):
    codigo, mensagens = rodar_vigia(monkeypatch, RuntimeError("postgresql://u:senha-x@h/db"))
    assert codigo == 1 and mensagens == []
    assert "senha-x" not in caplog.text


def test_vigia_sem_variaveis_sai_com_erro(monkeypatch):
    assert vigia.main([], {}) == 1


# --- vigia: notifier parado (fila no Postgres) --------------------------------

def test_vigia_avisa_fila_parada_com_coleta_em_dia(monkeypatch):
    codigo, mensagens = rodar_vigia(monkeypatch, M(10), fila=(7, M(35)))
    assert codigo == 0 and len(mensagens) == 1
    assert "7 promoção(ões) na fila" in mensagens[0] and "35 min" in mensagens[0]


def test_vigia_quieto_com_fila_andando(monkeypatch):
    assert rodar_vigia(monkeypatch, M(10), fila=(3, M(2))) == (0, [])
    # Já avisou na execução anterior; o lembrete vem pela mesma regra da coleta.
    assert rodar_vigia(monkeypatch, M(10), fila=(3, M(70))) == (0, [])


def test_vigia_respeita_limite_da_fila_do_ambiente(monkeypatch):
    assert rodar_vigia(monkeypatch, M(10), fila=(1, M(35)), VIGIA_FILA_LIMITE_MINUTOS="60") == (0, [])


def test_vigia_avisa_coleta_e_fila_paradas_juntas(monkeypatch):
    codigo, mensagens = rodar_vigia(monkeypatch, M(100), fila=(2, M(40)))
    assert codigo == 0 and len(mensagens) == 2
    assert "sem coletar" in mensagens[0] and "na fila" in mensagens[1]


def test_vigia_sem_permissao_na_fila_segue_conferindo_a_coleta(monkeypatch, caplog):
    codigo, mensagens = rodar_vigia(monkeypatch, M(100), fila=vigia.FilaSemPermissao())
    assert codigo == 0 and len(mensagens) == 1 and "sem coletar" in mensagens[0]
    assert "sql/009_vigia_le_fila.sql" in caplog.text


def test_vigia_falha_ao_ler_a_fila_sai_com_erro_sem_vazar(monkeypatch, caplog):
    codigo, mensagens = rodar_vigia(monkeypatch, M(10), fila=RuntimeError("postgresql://u:senha-x@h/db"))
    assert codigo == 1 and mensagens == []
    assert "senha-x" not in caplog.text
