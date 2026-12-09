"""O que todo scraper de loja tem em comum.

Cada loja muda só na extração (como ler o preço do HTML dela). O resto, visitar
uma lista fixa de URLs, esperar entre requisições e não deixar uma página com
problema derrubar a rodada, vive aqui, em ColetorPorUrls.

Para adicionar uma loja:
1. escreva uma função pura extrair_produto(html) -> ProdutoExtraido;
2. crie uma subclasse de ColetorPorUrls com `loja` e `extrair` definidos;
3. registre a fábrica em interfaces/agendador.py.

Listagens de categoria (várias páginas de produtos) têm a base própria,
ColetorDeListagem, em infrastructure/scrapers/listagem.py.
"""

import logging
import time
from abc import abstractmethod
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Callable, Iterator, Optional
from urllib.parse import urljoin, urlsplit

import requests

from application.portas import (
    ColetorDePrecos,
    ObservacaoDeProduto,
    PrecoColetado,
    ProdutoSemEstoque,
)
from domain.cupom import Cupom
from domain.preco import Preco

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)

logger = logging.getLogger(__name__)


class PaginaInvalida(ValueError):
    """O HTML recebido não tem o formato esperado de uma página de produto."""


@dataclass(frozen=True)
class ProdutoExtraido:
    """Dados crus de um produto, como a loja os entrega. Ainda não é domínio."""

    produto_id: str
    nome: str
    preco_avista: Decimal
    disponivel: bool
    cupom: Optional[Cupom] = field(default=None, kw_only=True)  # anunciado na página, se houver
    preco_de: Optional[Decimal] = field(default=None, kw_only=True)  # preço "de" da loja, se houver    


# Só estes endereços podem ser baixados. A lista de URLs vem do produtos.json ou
# da tabela produtos_monitorados; sem esta trava, um endereço errado (ou mal-
# intencionado) faria o bot acessar qualquer servidor, inclusive da rede local.
HOSTS_PERMITIDOS = frozenset({"www.kabum.com.br", "www.americanas.com.br"})
MAX_REDIRECIONAMENTOS = 5
# Uma página de produto ou listagem tem algumas centenas de KB; 8 MB é folga
# grande e impede que uma resposta gigante (ou sem fim) encha a memória.
LIMITE_BYTES = 8 * 1024 * 1024
_PEDACO = 64 * 1024


class DownloadRecusado(requests.RequestException):
    """Endereço fora das lojas, redirecionamento demais ou página grande demais.

    É uma RequestException: os coletores já tratam esse erro como "página com
    problema" (log de aviso e segue para a próxima), sem derrubar a rodada.
    """


def conferir_endereco(url: str, hosts: frozenset[str] = HOSTS_PERMITIDOS) -> None:
    partes = urlsplit(url)
    if partes.scheme != "https":
        raise DownloadRecusado(f"só https é permitido: {partes.scheme or 'sem esquema'}://{partes.hostname}")
    if partes.hostname not in hosts or partes.port not in (None, 443) or partes.username or partes.password:
        raise DownloadRecusado(f"endereço fora das lojas monitoradas: {partes.hostname}")


def baixar_html(
    url: str,
    timeout: float = 15.0,
    hosts: frozenset[str] = HOSTS_PERMITIDOS,
    limite_bytes: int = LIMITE_BYTES,
    sessao=requests,
) -> str:
    """Baixa uma página de uma das lojas e devolve o HTML como texto.

    Segue redirecionamentos um a um (até MAX_REDIRECIONAMENTOS), conferindo
    cada destino, e lê no máximo limite_bytes.
    """
    for _ in range(MAX_REDIRECIONAMENTOS + 1):
        conferir_endereco(url, hosts)
        resposta = sessao.get(
            url, headers={"User-Agent": _USER_AGENT}, timeout=timeout,
            allow_redirects=False, stream=True,
        )
        try:
            if resposta.is_redirect:
                destino = resposta.headers.get("Location", "")
                url = urljoin(url, destino)
                continue
            resposta.raise_for_status()
            return _ler_com_limite(resposta, limite_bytes)
        finally:
            resposta.close()
    raise DownloadRecusado(f"mais de {MAX_REDIRECIONAMENTOS} redirecionamentos")


def _ler_com_limite(resposta, limite_bytes: int) -> str:
    declarado = resposta.headers.get("Content-Length")
    if declarado and declarado.isdigit() and int(declarado) > limite_bytes:
        raise DownloadRecusado(f"página grande demais ({int(declarado)} bytes)")
    conteudo = bytearray()
    for pedaco in resposta.iter_content(_PEDACO):
        conteudo += pedaco
        if len(conteudo) > limite_bytes:
            raise DownloadRecusado(f"página grande demais (mais de {limite_bytes} bytes)")
    # resposta.encoding vem do cabeçalho Content-Type, como em resposta.text
    # (text/* sem charset vira ISO-8859-1); sem cabeçalho nenhum, utf-8.
    codificacao = resposta.encoding or "utf-8"
    return bytes(conteudo).decode(codificacao, errors="replace")


class ColetorPorUrls(ColetorDePrecos):
    """Monitora uma lista fixa de URLs de produto de uma loja.

    Recebe a função de download no construtor para que os testes possam
    injetar uma versão falsa, sem rede. categorias diz, por URL, a categoria
    que o produto daquela página recebe.
    """

    loja: str  # cada subclasse define o nome da loja

    def __init__(
        self,
        urls: list[str],
        baixar: Callable[[str], str] = baixar_html,
        intervalo_segundos: float = 2.0,
        esperar: Callable[[float], None] = time.sleep,
        categorias: Optional[dict[str, str]] = None,
    ):
        self.urls = list(urls)
        self._categorias = dict(categorias or {})
        self._baixar = baixar
        self._intervalo = intervalo_segundos
        self._esperar = esperar

    @abstractmethod 
    def extrair(self, html: str) -> ProdutoExtraido:
        """Lê o HTML da loja e devolve o produto. Deve lançar PaginaInvalida se não conseguir."""

    def iterar(self) -> Iterator[ObservacaoDeProduto]:
        for posicao, url in enumerate(self.urls):
            if posicao > 0 and self._intervalo > 0:
                self._esperar(self._intervalo)

            item = self._coletar_um(url)
            if item is not None:
                yield item

    def _coletar_um(self, url: str) -> Optional[ObservacaoDeProduto]:
        try:
            produto = self.extrair(self._baixar(url))
        except (requests.RequestException, PaginaInvalida) as erro:
            # Uma página com problema não pode derrubar a rodada inteira.
            logger.warning("%s: falha ao coletar %s: %s", self.loja, url, erro)
            return None
        item = converter(produto, url, self.loja)
        categoria = self._categorias.get(url)
        if categoria is not None and isinstance(item, PrecoColetado):
            item = replace(item, categoria=categoria)
        return item


def converter(
    produto: ProdutoExtraido, url: str, loja: str, registrar_no_log: bool = True
) -> ObservacaoDeProduto:
    """Transforma o produto cru em PrecoColetado; produto sem estoque vira ProdutoSemEstoque.

    Compartilhada entre os coletores de produto e de listagem, para que o log e
    as regras de conversão sejam os mesmos. registrar_no_log=False serve para
    um preço provisório, que ainda pode ser trocado pelo da página do produto.
    """
    if not produto.disponivel:
        if registrar_no_log:
            logger.info("%s: produto %s sem estoque", loja, produto.produto_id)
        return ProdutoSemEstoque(produto.produto_id, loja)

    if registrar_no_log:
        logger.info(
            "%s: produto %s a R$ %s (%s)%s",
            loja,
            produto.produto_id,
            produto.preco_avista,
            produto.nome[:50],
            f" cupom {produto.cupom.codigo}" if produto.cupom else "",
        )
    return PrecoColetado(
        produto_id=produto.produto_id,
        loja=loja,
        preco=Preco(produto.preco_avista),
        nome=produto.nome,
        url=url,
        cupom=produto.cupom,
        preco_de=Preco(produto.preco_de) if produto.preco_de else None,
    )
