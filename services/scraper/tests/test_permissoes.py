"""Cada usuário do banco só faz o que a função dele precisa (sql/003, sql/006, sql/007, sql/008 e sql/009).

Integração real, opt-in, como test_postgres.py: TEST_DATABASE_URL deve apontar a um
banco *_test com um usuário que cria bancos e usuários (o do Docker local e o do CI
podem). Os usuários painel_leitura, scraper_bot, notifier_bot e vigia_leitura valem para o servidor inteiro, então
o teste só define senhas aleatórias para eles; os bancos de nome aleatório são apagados.
"""

import os
import secrets
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from application.portas import ColetorDePrecos, PrecoColetado, ProdutoSemEstoque
from application.processar_coleta import ProcessarColeta
from domain.preco import Preco
from infrastructure.mensageria.postgres import PublicadorPostgres
from infrastructure.persistencia.postgres import (
    FonteDeProdutosPostgres, OfertaRepositorioPostgres, categorias_conhecidas, conectar,
)

SQL = Path(__file__).resolve().parents[3] / 'sql'
NEGADO = (psycopg.errors.InsufficientPrivilege, psycopg.errors.ReadOnlySqlTransaction)


@pytest.fixture
def usuarios():
    """Banco descartável com o schema e os usuários; devolve a URL de cada um."""
    url = os.environ.get('TEST_DATABASE_URL')
    if not url:
        pytest.skip('Defina TEST_DATABASE_URL para testar as permissões num PostgreSQL real')
    if not conninfo_to_dict(url).get('dbname', '').endswith('_test'):
        pytest.fail('TEST_DATABASE_URL deve apontar a um banco com sufixo _test')
    nome = f'bot_promocoes_{uuid4().hex}_test'
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(nome)))
        dono = make_conninfo(url, dbname=nome)
        try:
            with psycopg.connect(dono, autocommit=True) as c:
                for arquivo in ('schema.sql', '003_painel_somente_leitura.sql', '006_usuario_scraper.sql',
                                '007_usuario_vigia.sql', '008_usuario_notifier.sql', '009_vigia_le_fila.sql'):
                    c.execute((SQL / arquivo).read_text(encoding='utf-8'))
                senhas = {papel: secrets.token_hex(16) for papel in ('painel_leitura', 'scraper_bot', 'notifier_bot',
                                                                       'vigia_leitura')}
                for papel, senha in senhas.items():
                    c.execute(sql.SQL('ALTER ROLE {} PASSWORD {}').format(
                        sql.Identifier(papel), sql.Literal(senha)))
                c.execute("INSERT INTO public.produtos_monitorados (loja,url,categoria) VALUES "
                          "('kabum','https://www.kabum.com.br/produto/1/x','perifericos')")
            yield {'dono': dono, **{papel: make_conninfo(dono, user=papel, password=senha)
                                    for papel, senha in senhas.items()}}
        finally:
            # Só o banco de nome aleatório criado acima é removido.
            admin.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(nome)))


def preco(produto_id, valor):
    return PrecoColetado(produto_id, 'kabum', Preco(Decimal(valor)), 'Produto',
                         f'https://www.kabum.com.br/produto/{produto_id}/x', categoria='perifericos')


def coletar(c, itens):
    class Coletor(ColetorDePrecos):
        def coletar(self):
            return itens
    return ProcessarColeta(Coletor(), OfertaRepositorioPostgres(c), PublicadorPostgres(c)).executar()


def negado(c, comando):
    with pytest.raises(NEGADO):
        c.execute(comando)


def test_scraper_faz_a_coleta_inteira_com_o_proprio_usuario(usuarios):
    with conectar(usuarios['scraper_bot']) as c:
        assert [p.url for p in FonteDeProdutosPostgres(c).listar()] == ['https://www.kabum.com.br/produto/1/x']
        assert 'perifericos' in categorias_conhecidas(c)
        assert coletar(c, [preco('1', '100'), preco('2', '50')]) == 0
        # Queda de 30%: vira promoção e o aviso entra na fila, na mesma transação.
        assert coletar(c, [preco('1', '70')]) == 1
        # Produto sem estoque: a oferta sai.
        assert coletar(c, [ProdutoSemEstoque('2', 'kabum')]) == 0
    with psycopg.connect(usuarios['dono']) as c:
        assert c.execute('SELECT count(*) FROM public.eventos_pendentes').fetchone()[0] == 1
        assert c.execute('SELECT array_agg(produto_id) FROM public.ofertas').fetchone()[0] == ['1']
        assert c.execute('SELECT count(*) FROM public.historico_precos').fetchone()[0] == 3


def test_scraper_nao_le_a_fila_nem_mexe_no_resto(usuarios):
    with conectar(usuarios['scraper_bot']) as c:
        negado(c, 'SELECT * FROM public.eventos_pendentes')
        negado(c, 'UPDATE public.eventos_pendentes SET enviado_em = now()')
        negado(c, "INSERT INTO public.produtos_monitorados (loja,url) VALUES ('kabum','https://x')")
        negado(c, 'DELETE FROM public.historico_precos')
        negado(c, "UPDATE public.categorias SET nome = 'x'")
        negado(c, 'TRUNCATE public.ofertas')
        negado(c, 'DROP TABLE public.ofertas')
        negado(c, 'CREATE TABLE public.intrusa (id int)')


def test_painel_so_le_ofertas_e_historico(usuarios):
    with conectar(usuarios['painel_leitura']) as c:
        assert c.execute('SELECT count(*) AS n FROM public.ofertas').fetchone()['n'] == 0
        assert c.execute('SELECT count(*) AS n FROM public.historico_precos').fetchone()['n'] == 0
        negado(c, 'SELECT * FROM public.eventos_pendentes')
        negado(c, 'SELECT * FROM public.referencias_precos')
        negado(c, 'SELECT * FROM public.produtos_monitorados')
        # Mesmo desligando o "só leitura" da sessão, o banco recusa a escrita.
        c.execute('SET default_transaction_read_only = off')
        negado(c, "DELETE FROM public.ofertas")
        negado(c, "INSERT INTO public.historico_precos (loja,produto_id,preco,preco_final) "
                  "VALUES ('kabum','1',1,1)")
        negado(c, 'DROP TABLE public.ofertas')


def test_verificacao_do_banco_funciona_com_o_scraper_bot(usuarios, monkeypatch, capsys):
    from interfaces import banco
    monkeypatch.setenv('DATABASE_URL', usuarios['scraper_bot'])
    monkeypatch.delenv('ADMIN_DATABASE_URL', raising=False)
    monkeypatch.setattr('sys.argv', ['banco'])
    banco.main()
    saida = capsys.readouterr().out
    assert 'ofertas: 0' in saida
    assert 'eventos_pendentes: sem permissão de leitura' in saida
    # Importar endereços muda a lista: com o scraper_bot, para com uma mensagem clara.
    monkeypatch.setattr('sys.argv', ['banco', '--importar-json'])
    with pytest.raises(SystemExit, match='ADMIN_DATABASE_URL'):
        banco.main()
    # Com o administrador em ADMIN_DATABASE_URL, a importação passa.
    monkeypatch.setenv('ADMIN_DATABASE_URL', usuarios['dono'])
    banco.main()
    assert 'produtos_monitorados:' in capsys.readouterr().out


# Mesma reserva do consumidor Go (services/notifier/internal/infrastructure/queue/postgres.go).
RESERVAR = """
UPDATE public.eventos_pendentes AS e
   SET reserva_token = gen_random_uuid(), reservado_ate = now() + interval '2 minutes'
  FROM (SELECT id FROM public.eventos_pendentes
         WHERE enviado_em IS NULL AND disponivel_em <= now()
           AND (reservado_ate IS NULL OR reservado_ate < now())
         ORDER BY disponivel_em, id LIMIT 10
           FOR UPDATE SKIP LOCKED) AS livres
 WHERE e.id = livres.id
RETURNING e.id, e.reserva_token"""


def test_notifier_reserva_adia_e_marca_os_avisos(usuarios):
    with conectar(usuarios['scraper_bot']) as c:
        coletar(c, [preco('1', '100')])
        assert coletar(c, [preco('1', '70')]) == 1
    with conectar(usuarios['notifier_bot']) as c:
        reservados = c.execute(RESERVAR).fetchall()
        assert len(reservados) == 1
        aviso, token = reservados[0]['id'], reservados[0]['reserva_token']
        # Falha no envio: volta para a fila mais tarde, com o erro guardado.
        assert c.execute(
            "UPDATE public.eventos_pendentes SET tentativas = tentativas + 1, ultimo_erro = 'x', "
            "disponivel_em = now() + make_interval(secs => 60), reservado_ate = NULL, reserva_token = NULL "
            "WHERE id = %s AND reserva_token = %s", (aviso, token)).rowcount == 1
        c.execute("UPDATE public.eventos_pendentes SET disponivel_em = now() WHERE id = %s", (aviso,))
        token = c.execute(RESERVAR).fetchone()['reserva_token']
        assert c.execute('UPDATE public.eventos_pendentes SET enviado_em = now() '
                         'WHERE id = %s AND reserva_token = %s', (aviso, token)).rowcount == 1
        assert c.execute(RESERVAR).fetchall() == []


def test_notifier_nao_cria_nem_apaga_avisos_nem_mexe_no_resto(usuarios):
    with conectar(usuarios['notifier_bot']) as c:
        negado(c, "INSERT INTO public.eventos_pendentes (payload) VALUES ('{}')")
        negado(c, 'DELETE FROM public.eventos_pendentes')
        negado(c, 'TRUNCATE public.eventos_pendentes')
        negado(c, 'SELECT * FROM public.ofertas')
        negado(c, 'SELECT * FROM public.historico_precos')
        negado(c, 'SELECT * FROM public.produtos_monitorados')
        negado(c, 'DROP TABLE public.eventos_pendentes')
        negado(c, 'CREATE TABLE public.intrusa (id int)')


def test_vigia_conta_a_fila_sem_ver_o_conteudo_dos_avisos(usuarios):
    from interfaces.vigia import CONSULTA, CONSULTA_FILA
    with conectar(usuarios['scraper_bot']) as c:
        coletar(c, [preco('1', '100')])
        assert coletar(c, [preco('1', '70')]) == 1
    with conectar(usuarios['vigia_leitura']) as c:
        assert c.execute(CONSULTA).fetchone()['atraso'] is not None
        fila = c.execute(CONSULTA_FILA).fetchone()
        assert fila['na_fila'] == 1 and fila['espera'] is not None
        negado(c, 'SELECT payload FROM public.eventos_pendentes')
        negado(c, 'SELECT ultimo_erro, reserva_token FROM public.eventos_pendentes')
        negado(c, 'SELECT * FROM public.historico_precos')
        c.execute('SET default_transaction_read_only = off')
        negado(c, 'UPDATE public.eventos_pendentes SET enviado_em = now()')
