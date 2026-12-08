"""Integração real, opt-in: TEST_DATABASE_URL deve apontar a um banco *_test.

Cria um banco descartável por teste; exige CREATEDB. Nunca limpa tabelas existentes.
Não usa rede de lojas, Redis, Telegram ou WhatsApp.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from application.portas import ColetorDePrecos, PrecoColetado
from application.processar_coleta import ProcessarColeta
from domain.cupom import Cupom
from domain.preco import Preco
from infrastructure.mensageria.console import PublicadorNoConsole
from infrastructure.mensageria.postgres import PublicadorPostgres
from infrastructure.mensageria.redis_streams import PublicadorRedis
from infrastructure.persistencia.postgres import (
    FonteDeProdutosPostgres, OfertaRepositorioPostgres, conectar,
)


@pytest.fixture
def banco():
    url = os.environ.get('TEST_DATABASE_URL')
    if not url:
        pytest.skip('Defina TEST_DATABASE_URL para testar PostgreSQL real e isolado')
    config = conninfo_to_dict(url)
    if not config.get('dbname', '').endswith('_test'):
        pytest.fail('TEST_DATABASE_URL deve apontar a um banco com sufixo _test')
    nome = f'bot_promocoes_{uuid4().hex}_test'
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(nome)))
        teste_url = make_conninfo(url, dbname=nome)
        try:
            with conectar(teste_url) as c:
                c.execute((Path(__file__).resolve().parents[3] / 'sql/schema.sql').read_text())
            yield teste_url
        finally:
            # Somente o banco de nome aleatório criado acima é removido.
            admin.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(nome)))


def item(valor='100', cupom=None, preco_de=None, produto_id='descoberto'):
    return PrecoColetado(produto_id, 'kabum', Preco(Decimal(valor)), 'Nome coletado',
                         f'https://www.kabum.com.br/produto/{produto_id}/produto', cupom,
                         Preco(Decimal(preco_de)) if preco_de else None)


def coletar(c, observacoes, publicador=None):
    class Coletor(ColetorDePrecos):
        def coletar(self):
            return observacoes
    return ProcessarColeta(Coletor(), OfertaRepositorioPostgres(c),
                           publicador or PublicadorPostgres(c)).executar()


def test_reinicio_historico_cupons_sem_repetir_promocao(banco):
    with conectar(banco) as c:
        assert coletar(c, [item()]) == 0
        assert coletar(c, [item('90', Cupom('VINTE', Decimal('20')), '110')]) == 1
    # Nova conexão e novo repositório: simula reinício, sem referência em memória.
    with conectar(banco) as c:
        oferta = OfertaRepositorioPostgres(c).buscar('descoberto', 'kabum')
        assert oferta.preco_referencia.valor == Decimal('100')
        assert oferta.preco_atual.valor == Decimal('90')
        assert oferta.preco_final.valor == Decimal('72.00')
        assert oferta.preco_de.valor == Decimal('110')
        assert oferta.cupom == Cupom('VINTE', Decimal('20'))
        assert oferta.em_promocao
        assert oferta.nome == 'Nome coletado'
        assert oferta.url.endswith('/descoberto/produto')
        assert coletar(c, [item('90', Cupom('VINTE', Decimal('20')), '110')]) == 0
        # A terceira coleta repete a segunda: o histórico guarda só mudanças.
        assert c.execute('SELECT count(*) AS n FROM public.historico_precos').fetchone()['n'] == 2
        rows = c.execute('SELECT payload FROM public.eventos_pendentes').fetchall()
        assert len(rows) == 1
        assert rows[0]['payload']['versao'] == 4
        assert rows[0]['payload']['preco_final'] == '72.00'
        # Cupom sem condição de desconto permanece desconhecido; cupom ausente é removido.
        assert coletar(c, [item('70', Cupom('CODIGO'))]) == 1
        assert OfertaRepositorioPostgres(c).buscar('descoberto', 'kabum').cupom.desconto_percentual is None
        coletar(c, [item('70')])
        assert OfertaRepositorioPostgres(c).buscar('descoberto', 'kabum').cupom is None


def test_rollback_oferta_historico_e_evento(banco):
    with conectar(banco) as c:
        coletar(c, [item()])
        class FalhaDepoisDeInserir(PublicadorPostgres):
            def publicar(self, evento):
                super().publicar(evento)
                raise RuntimeError('falha simulada depois do INSERT do evento')
        with pytest.raises(RuntimeError, match='falha simulada'):
            coletar(c, [item('80')], FalhaDepoisDeInserir(c))
        assert OfertaRepositorioPostgres(c).buscar('descoberto', 'kabum').preco_atual.valor == Decimal('100')
        assert c.execute('SELECT count(*) AS n FROM public.historico_precos').fetchone()['n'] == 1
        assert c.execute('SELECT count(*) AS n FROM public.eventos_pendentes').fetchone()['n'] == 0
        assert coletar(c, [item('80')]) == 1
        assert c.execute('SELECT count(*) AS n FROM public.historico_precos').fetchone()['n'] == 2
        assert c.execute('SELECT count(*) AS n FROM public.eventos_pendentes').fetchone()['n'] == 1


def test_fonte_categoria_e_produtos_descobertos_individuais(banco):
    from interfaces.composicao import executar_rodada
    with conectar(banco) as c:
        c.execute("INSERT INTO public.produtos_monitorados (loja,url,tipo,paginas) VALUES ('kabum','https://www.kabum.com.br/hardware','listagem',2)")
        fonte = FonteDeProdutosPostgres(c)
        assert fonte.listar()[0].paginas == 2
        class Listagem(ColetorDePrecos):
            def coletar(self):
                return [item(produto_id='1'), item(produto_id='2')]
        fabricas = {('kabum', 'listagem'): lambda _, __: Listagem()}
        executar_rodada(fonte, OfertaRepositorioPostgres(c), PublicadorPostgres(c), fabricas)
        assert c.execute('SELECT count(*) AS n FROM public.ofertas').fetchone()['n'] == 2
        assert c.execute('SELECT count(*) AS n FROM public.historico_precos').fetchone()['n'] == 2


def test_console_e_redis_com_persistencia(banco):
    mensagens = []
    class RedisFalso:
        def xadd(self, stream, fields, **opcoes):
            mensagens.append((stream, fields))
    with conectar(banco) as c:
        coletar(c, [item()])
        assert coletar(c, [item('80')], PublicadorNoConsole(escrever=mensagens.append)) == 1
        assert coletar(c, [item('60')], PublicadorRedis(RedisFalso())) == 1
        assert len(mensagens) == 2
        assert mensagens[1][0] == 'promocoes'
        assert c.execute('SELECT count(*) AS n FROM public.eventos_pendentes').fetchone()['n'] == 0


def test_coletores_concorrentes_nao_repetem_evento(banco):
    def rodada():
        with conectar(banco) as c:
            return coletar(c, [item('80', preco_de='100')])
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: rodada(), range(2))) == [0, 1]
    with conectar(banco) as c:
        assert c.execute('SELECT count(*) AS n FROM public.ofertas').fetchone()['n'] == 1
        # As duas coletas são iguais: a segunda, serializada pelo lock, não repete a linha.
        assert c.execute('SELECT count(*) AS n FROM public.historico_precos').fetchone()['n'] == 1
        assert c.execute('SELECT count(*) AS n FROM public.eventos_pendentes').fetchone()['n'] == 1


def test_rls_e_permissoes_publicas(banco):
    with conectar(banco) as c:
        rows = c.execute("SELECT relrowsecurity FROM pg_class WHERE oid IN ('public.ofertas'::regclass,'public.historico_precos'::regclass,'public.produtos_monitorados'::regclass,'public.eventos_pendentes'::regclass)").fetchall()
        assert len(rows) == 4 and all(row['relrowsecurity'] for row in rows)
        c.execute('CREATE ROLE visitante_bot_sem_acesso')
        try:
            with c.transaction():
                c.execute('SET LOCAL ROLE visitante_bot_sem_acesso')
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with c.transaction():
                        c.execute('SELECT * FROM public.ofertas')
        finally:
            c.execute('DROP ROLE visitante_bot_sem_acesso')


def test_de_inflado_e_conferido_pelo_historico_do_banco(banco):
    """Caso da RTX 5060 de 18/11: o bot já viu R$ 3.199,99; "de R$ 6.678 por R$ 4.500" não passa."""
    with conectar(banco) as c:
        coletar(c, [item('3670.64', produto_id='rtx')])
        coletar(c, [item('3199.99', produto_id='rtx')])
        # As duas coletas vão 10 dias para o passado: o bot "acompanha" o produto há 10 dias.
        c.execute("UPDATE public.historico_precos SET coletado_em = coletado_em - interval '10 days'")

        assert coletar(c, [item('4500.00', preco_de='6678.23', produto_id='rtx')]) == 0
        assert coletar(c, [item('3100.00', preco_de='6678.23', produto_id='rtx')]) == 1

        payload = c.execute('SELECT payload FROM public.eventos_pendentes').fetchone()['payload']
        assert payload['versao'] == 4
        assert payload['base_desconto'] == 'menor_30_dias'
        assert payload['preco_referencia'] == '6678.23'


def test_produto_recem_descoberto_tem_de_marcado_como_da_loja(banco):
    with conectar(banco) as c:
        assert coletar(c, [item('1000', preco_de='1250', produto_id='novo')]) == 1
        payload = c.execute('SELECT payload FROM public.eventos_pendentes').fetchone()['payload']
        assert payload['base_desconto'] == 'preco_de_loja'


def test_historico_guarda_so_mudancas_e_ofertas_guarda_a_ultima_visita(banco):
    with conectar(banco) as c:
        contar = lambda: c.execute('SELECT count(*) AS n FROM public.historico_precos').fetchone()['n']
        visto_em = lambda: c.execute('SELECT atualizada_em FROM public.ofertas').fetchone()['atualizada_em']
        coletar(c, [item('100')])
        primeira_visita = visto_em()
        coletar(c, [item('100')])
        coletar(c, [item('100.00')])  # mesmo valor com outra escala
        assert contar() == 1
        assert visto_em() > primeira_visita
        coletar(c, [item('100', Cupom('DEZ'))])            # cupom apareceu
        coletar(c, [item('100', Cupom('DEZ', Decimal('10')))])  # percentual apareceu
        coletar(c, [item('100', Cupom('DEZ', Decimal('10')), '150')])  # "de" apareceu
        coletar(c, [item('100', Cupom('DEZ', Decimal('10')), '150')])
        assert contar() == 4


def test_preco_parado_ha_mais_de_30_dias_continua_sendo_o_menor_da_janela(banco):
    with conectar(banco) as c:
        coletar(c, [item('3199.99')])
        c.execute("UPDATE public.historico_precos SET coletado_em = coletado_em - interval '40 days'")
        coletar(c, [item('3199.99')])  # preço igual: nenhuma linha nova
        assert c.execute('SELECT count(*) AS n FROM public.historico_precos').fetchone()['n'] == 1
        historico = OfertaRepositorioPostgres(c).historico_recente('descoberto', 'kabum')
        assert historico.menor_preco_30_dias.valor == Decimal('3199.99')
        assert 39.9 < historico.dias_acompanhado < 40.1
        # Um preço que mudou dentro da janela também entra na conta.
        coletar(c, [item('3499.99')])
        historico = OfertaRepositorioPostgres(c).historico_recente('descoberto', 'kabum')
        assert historico.menor_preco_30_dias.valor == Decimal('3199.99')


def test_origem_e_desconto_da_promocao_ficam_gravados_na_oferta(banco):
    with conectar(banco) as c:
        ler = lambda: c.execute('SELECT em_promocao, base_desconto, desconto_percentual FROM public.ofertas').fetchone()
        coletar(c, [item('100')])
        assert ler() == {'em_promocao': False, 'base_desconto': None, 'desconto_percentual': None}
        coletar(c, [item('80')])
        assert ler() == {'em_promocao': True, 'base_desconto': 'referencia', 'desconto_percentual': Decimal('20.00')}
        # Reiniciar não perde a origem: ela volta com a oferta.
        assert OfertaRepositorioPostgres(c).buscar('descoberto', 'kabum').base_desconto == 'referencia'
        coletar(c, [item('99')])
        assert ler() == {'em_promocao': False, 'base_desconto': None, 'desconto_percentual': None}


def test_banco_recusa_origem_fora_de_promocao(banco):
    with conectar(banco) as c:
        coletar(c, [item('100')])
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("UPDATE public.ofertas SET base_desconto = 'referencia' WHERE NOT em_promocao")


class ContaComandos:
    """Conexão que conta os comandos enviados: cada um é uma ida e volta ao banco."""

    def __init__(self, conexao):
        self._conexao = conexao
        self.comandos = 0

    def execute(self, *args, **kwargs):
        self.comandos += 1
        return self._conexao.execute(*args, **kwargs)

    def __getattr__(self, nome):
        return getattr(self._conexao, nome)


def test_cada_produto_custa_poucas_idas_ao_banco(banco):
    # Com o banco remoto, cada ida e volta custa ~55 ms: o número de comandos por
    # produto decide o tempo da rodada. Além do BEGIN e do COMMIT, são três: a trava,
    # a leitura (oferta, referência e histórico juntos) e a gravação das três tabelas.
    with conectar(banco) as c:
        coletar(c, [item('100', produto_id=str(i)) for i in range(5)])
        contada = ContaComandos(c)
        assert coletar(contada, [item('80', produto_id=str(i)) for i in range(5)]) == 5
        # 5 produtos × (trava + leitura + gravação) + 5 eventos na fila (caiu 20%).
        assert contada.comandos == 5 * 3 + 5
        assert c.execute('SELECT count(*) AS n FROM public.historico_precos').fetchone()['n'] == 10


# --- categoria ---------------------------------------------------------------


def test_categoria_fica_gravada_na_oferta_e_vai_no_evento(banco):
    from dataclasses import replace
    import json
    with conectar(banco) as c:
        coletar(c, [replace(item('100'), categoria='notebooks')])
        assert coletar(c, [replace(item('80'), categoria='notebooks')]) == 1
        linha = c.execute("SELECT categoria FROM public.ofertas WHERE produto_id='descoberto'").fetchone()
        assert linha['categoria'] == 'notebooks'
        payload = c.execute('SELECT payload FROM public.eventos_pendentes').fetchone()['payload']
        assert payload['versao'] == 4 and payload['categoria'] == 'notebooks'
    with conectar(banco) as c:
        assert OfertaRepositorioPostgres(c).buscar('descoberto', 'kabum').categoria == 'notebooks'


def test_fonte_postgres_le_a_categoria_do_endereco(banco):
    with conectar(banco) as c:
        c.execute("INSERT INTO public.produtos_monitorados (loja,url,tipo,paginas,categoria) "
                  "VALUES ('kabum','https://www.kabum.com.br/gamer/consoles','listagem',1,'consoles')")
        assert FonteDeProdutosPostgres(c).listar()[0].categoria == 'consoles'


def test_tabela_categorias_vem_preenchida_e_protegida(banco):
    from infrastructure.persistencia.postgres import categorias_conhecidas
    with conectar(banco) as c:
        conhecidas = categorias_conhecidas(c)
        assert {'placas-de-video', 'fontes', 'consoles', 'notebooks', 'pcs-montados'} <= conhecidas
        assert len(conhecidas) == 12
        assert c.execute("SELECT relrowsecurity FROM pg_class "
                         "WHERE oid = 'public.categorias'::regclass").fetchone()['relrowsecurity']


def test_categorias_do_produtos_json_existem_no_banco(banco):
    from infrastructure.persistencia.postgres import categorias_conhecidas
    from infrastructure.persistencia.produtos_json import FonteDeProdutosJson
    from interfaces.composicao import ARQUIVO_PADRAO, categorias_desconhecidas
    with conectar(banco) as c:
        produtos = FonteDeProdutosJson(ARQUIVO_PADRAO).listar()
        assert categorias_desconhecidas(produtos, categorias_conhecidas(c)) == []


def test_sem_a_migracao_005_o_erro_diz_o_que_rodar(banco):
    from application.portas import BancoDesatualizado
    from infrastructure.persistencia.postgres import categorias_conhecidas
    with conectar(banco) as c:
        c.execute('DROP TABLE public.categorias')
        with pytest.raises(BancoDesatualizado, match='005_categorias'):
            categorias_conhecidas(c)


def test_migracao_005_leva_um_banco_antigo_ao_schema_atual(banco):
    raiz = Path(__file__).resolve().parents[3]
    with conectar(banco) as c:
        c.execute('DROP TABLE public.categorias')
        c.execute('ALTER TABLE public.ofertas DROP COLUMN categoria')
        c.execute('ALTER TABLE public.produtos_monitorados DROP COLUMN categoria')
        c.execute((raiz / 'sql/005_categorias.sql').read_text(encoding='utf-8'))
        colunas = c.execute(
            "SELECT table_name FROM information_schema.columns WHERE column_name='categoria' "
            "AND table_schema='public' ORDER BY table_name").fetchall()
        assert [r['table_name'] for r in colunas] == ['ofertas', 'produtos_monitorados']
        assert c.execute('SELECT count(*) AS n FROM public.categorias').fetchone()['n'] == 12
