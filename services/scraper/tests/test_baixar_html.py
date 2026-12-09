"""Limites do download: só as lojas, redirecionamentos conferidos, tamanho máximo."""

import pytest
import requests

from infrastructure.scrapers.base import (
    MAX_REDIRECIONAMENTOS,
    DownloadRecusado,
    baixar_html,
)

KABUM = "https://www.kabum.com.br/produto/1/x"


class RespostaFalsa:
    def __init__(self, status=200, corpo=b"<html>ok</html>", headers=None, encoding="utf-8"):
        self.status_code = status
        self.headers = dict(headers or {})
        self.encoding = encoding
        self._corpo = corpo
        self.lidos = 0
        self.fechada = False

    @property
    def is_redirect(self):
        return self.status_code in (301, 302, 303, 307, 308) and "Location" in self.headers

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def iter_content(self, tamanho):
        for i in range(0, len(self._corpo), tamanho):
            self.lidos += 1
            yield self._corpo[i:i + tamanho]

    def close(self):
        self.fechada = True


class SessaoFalsa:
    def __init__(self, respostas):
        self.respostas = dict(respostas)
        self.pedidos = []

    def get(self, url, headers, timeout, allow_redirects, stream):
        assert allow_redirects is False and stream is True
        self.pedidos.append(url)
        return self.respostas[url]


def test_baixa_pagina_da_loja():
    sessao = SessaoFalsa({KABUM: RespostaFalsa(corpo="<html>preço</html>".encode())})
    assert baixar_html(KABUM, sessao=sessao) == "<html>preço</html>"
    assert sessao.respostas[KABUM].fechada


@pytest.mark.parametrize("url", [
    "http://www.kabum.com.br/produto/1",            # sem https
    "https://kabum.com.br.evil.com/produto/1",      # parecido, mas outro site
    "https://localhost/admin",                      # rede local
    "https://169.254.169.254/latest/meta-data",     # metadados de nuvem
    "https://www.kabum.com.br:8443/produto/1",      # porta estranha
    "https://user:senha@www.kabum.com.br/produto/1",
    "file:///etc/passwd",
])
def test_recusa_endereco_fora_das_lojas_sem_fazer_requisicao(url):
    sessao = SessaoFalsa({})
    with pytest.raises(DownloadRecusado):
        baixar_html(url, sessao=sessao)
    assert sessao.pedidos == []


def test_segue_redirecionamento_dentro_da_loja():
    destino = "https://www.kabum.com.br/produto/1/nome-novo"
    sessao = SessaoFalsa({
        KABUM: RespostaFalsa(301, headers={"Location": "/produto/1/nome-novo"}),
        destino: RespostaFalsa(corpo=b"<html>novo</html>"),
    })
    assert baixar_html(KABUM, sessao=sessao) == "<html>novo</html>"
    assert sessao.pedidos == [KABUM, destino]


def test_recusa_redirecionamento_para_fora_da_loja():
    sessao = SessaoFalsa({KABUM: RespostaFalsa(302, headers={"Location": "https://outro.site/x"})})
    with pytest.raises(DownloadRecusado, match="outro.site"):
        baixar_html(KABUM, sessao=sessao)
    assert sessao.pedidos == [KABUM]


def test_recusa_redirecionamento_sem_fim():
    respostas = {}
    for i in range(MAX_REDIRECIONAMENTOS + 2):
        respostas[f"{KABUM}{i}"] = RespostaFalsa(302, headers={"Location": f"{KABUM}{i + 1}"})
    with pytest.raises(DownloadRecusado, match="redirecionamentos"):
        baixar_html(f"{KABUM}0", sessao=SessaoFalsa(respostas))


def test_recusa_pela_content_length_sem_ler_o_corpo():
    resposta = RespostaFalsa(corpo=b"x" * 100, headers={"Content-Length": "999999"})
    with pytest.raises(DownloadRecusado, match="grande demais"):
        baixar_html(KABUM, limite_bytes=1000, sessao=SessaoFalsa({KABUM: resposta}))
    assert resposta.lidos == 0


def test_para_de_ler_quando_passa_do_limite_mesmo_sem_content_length():
    resposta = RespostaFalsa(corpo=b"x" * (200 * 1024))
    with pytest.raises(DownloadRecusado, match="grande demais"):
        baixar_html(KABUM, limite_bytes=100 * 1024, sessao=SessaoFalsa({KABUM: resposta}))
    assert resposta.lidos < 4   # não leu a página inteira
    assert resposta.fechada


def test_erro_http_continua_sendo_erro_http():
    with pytest.raises(requests.HTTPError):
        baixar_html(KABUM, sessao=SessaoFalsa({KABUM: RespostaFalsa(503)}))


def test_usa_o_charset_do_cabecalho():
    resposta = RespostaFalsa(corpo="preço".encode("latin-1"), encoding="ISO-8859-1")
    assert baixar_html(KABUM, sessao=SessaoFalsa({KABUM: resposta})) == "preço"


def test_recusa_e_tratada_como_pagina_com_problema():
    # Os coletores capturam RequestException: a recusa não derruba a rodada.
    assert issubclass(DownloadRecusado, requests.RequestException)
