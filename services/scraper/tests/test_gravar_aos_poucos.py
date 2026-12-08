"""A rodada grava cada produto assim que ele é visto, não só no fim.

Antes, o ColetorComposto juntava as observações de todas as lojas e só então a
rodada começava a gravar: depois de dias parado (tudo mudou, tudo é conferido),
a primeira rodada passava quase uma hora sem gravar nada e parecia travada, e um
erro no meio perdia tudo o que já tinha sido coletado.
"""

from decimal import Decimal

import pytest

from application.portas import ColetorDePrecos, PrecoColetado, ProdutoMonitorado
from application.processar_coleta import ProcessarColeta
from domain.preco import Preco
from infrastructure.mensageria.console import PublicadorNoConsole
from infrastructure.persistencia.memoria import OfertaRepositorioEmMemoria
from infrastructure.scrapers.listagem import ColetorDeListagem, ItemDeListagem, PaginaDeListagem
from infrastructure.scrapers.base import ProdutoExtraido
from interfaces.composicao import ColetorComposto


def preco(produto_id, loja="loja", valor="100"):
    return PrecoColetado(produto_id, loja, Preco(Decimal(valor)))


class ColetorQueAnota(ColetorDePrecos):
    """Entrega itens um a um e anota quantos o repositório já tinha a cada entrega."""

    def __init__(self, itens, repositorio, anotacoes, falhar_depois=None):
        self.itens = itens
        self.repositorio = repositorio
        self.anotacoes = anotacoes
        self.falhar_depois = falhar_depois

    def iterar(self):
        for posicao, item in enumerate(self.itens):
            if self.falhar_depois is not None and posicao == self.falhar_depois:
                raise ConnectionError("internet caiu no meio da rodada")
            self.anotacoes.append(len(self.repositorio._ofertas))
            yield item


def test_cada_produto_e_gravado_antes_do_proximo_ser_coletado():
    repositorio = OfertaRepositorioEmMemoria()
    anotacoes = []
    coletor = ColetorComposto([
        ColetorQueAnota([preco("a1"), preco("a2")], repositorio, anotacoes),
        ColetorQueAnota([preco("b1")], repositorio, anotacoes),
    ])

    ProcessarColeta(coletor, repositorio, PublicadorNoConsole()).executar()

    # Ao entregar o 2º item, o 1º já estava gravado; ao entregar o 3º, os dois primeiros.
    assert anotacoes == [0, 1, 2]
    assert len(repositorio._ofertas) == 3


def test_erro_no_meio_da_rodada_nao_perde_o_que_ja_foi_gravado():
    repositorio = OfertaRepositorioEmMemoria()
    coletor = ColetorComposto([
        ColetorQueAnota([preco("a1"), preco("a2"), preco("a3")], repositorio, [], falhar_depois=2),
    ])

    with pytest.raises(ConnectionError):
        ProcessarColeta(coletor, repositorio, PublicadorNoConsole()).executar()

    assert sorted(pid for pid, _ in repositorio._ofertas) == ["a1", "a2"]


class ListagemFalsa(ColetorDeListagem):
    loja = "falsa"

    def __init__(self, paginas_baixadas, **kw):
        super().__init__([ProdutoMonitorado("falsa", "https://falsa/cat", tipo="listagem", paginas=3)],
                         baixar=self._baixar_falso, intervalo_segundos=0, **kw)
        self.paginas_baixadas = paginas_baixadas

    def _baixar_falso(self, url):
        self.paginas_baixadas.append(url)
        return url

    def url_da_pagina(self, url_listagem, numero):
        return f"{url_listagem}?p={numero}"

    def extrair_pagina(self, html):
        numero = int(html.rsplit("=", 1)[1])
        itens = [ItemDeListagem(ProdutoExtraido(f"p{numero}", "Produto", Decimal("10"), True), html)]
        return PaginaDeListagem(itens=itens, pagina_atual=numero, total_paginas=3)


def test_listagem_entrega_cada_pagina_antes_de_baixar_a_seguinte():
    baixadas = []
    coletor = ListagemFalsa(baixadas)
    produtos = coletor.iterar()

    assert next(produtos).produto_id == "p1"
    assert len(baixadas) == 1          # a página 2 ainda nem foi pedida
    assert [i.produto_id for i in produtos] == ["p2", "p3"]
    assert len(baixadas) == 3


def test_coletar_continua_devolvendo_a_lista_inteira():
    assert [i.produto_id for i in ListagemFalsa([]).coletar()] == ["p1", "p2", "p3"]
    composto = ColetorComposto([ListagemFalsa([]), ListagemFalsa([])])
    assert len(composto.coletar()) == 6


def test_adaptador_antigo_que_so_define_coletar_continua_funcionando():
    class SoColetar(ColetorDePrecos):
        def coletar(self):
            return [preco("x")]

    assert [i.produto_id for i in SoColetar().iterar()] == ["x"]


def test_adaptador_sem_coletar_nem_iterar_avisa_o_erro():
    class Vazio(ColetorDePrecos):
        pass

    with pytest.raises(NotImplementedError):
        list(Vazio().iterar())
