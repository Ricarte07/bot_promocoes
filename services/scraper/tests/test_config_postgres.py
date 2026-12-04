import pytest

from infrastructure.persistencia.postgres import conectar
from interfaces.agendador import main


def test_postgres_sem_url_nao_usa_memoria():
    with pytest.raises(ValueError, match='DATABASE_URL'):
        conectar('')


def test_configuracao_impede_fila_postgres_com_memoria():
    with pytest.raises(SystemExit) as erro:
        main(['--persistencia', 'memoria', '--eventos', 'postgres'])
    assert erro.value.code == 2


def test_configuracao_impede_redis_sem_url(monkeypatch):
    monkeypatch.setenv('REDIS_URL', '')
    with pytest.raises(SystemExit) as erro:
        main(['--persistencia', 'memoria', '--eventos', 'redis'])
    assert erro.value.code == 2


def test_falha_postgres_sem_fallback(monkeypatch, caplog):
    monkeypatch.setenv('DATABASE_URL', '')
    with pytest.raises(SystemExit) as erro:
        main(['--persistencia', 'postgres', '--eventos', 'console', '--uma-vez'])
    assert erro.value.code == 1
    assert 'Não houve troca automática para memória' in caplog.text


def test_falha_de_conexao_nao_expoe_credenciais(monkeypatch):
    import psycopg
    def falhar(**opcoes):
        raise psycopg.OperationalError('senha-secreta que não deve aparecer')
    monkeypatch.setattr(psycopg, 'connect', falhar)
    with pytest.raises(RuntimeError, match='Não foi possível conectar') as erro:
        conectar('postgresql://usuario:senha-secreta@db.exemplo.com/postgres?sslmode=verify-full')
    assert 'senha-secreta' not in str(erro.value)


def test_conexao_remota_exige_ssl():
    with pytest.raises(ValueError, match='sslmode'):
        conectar('postgresql://usuario:senha@db.exemplo.com/postgres?sslmode=disable')


def test_conexao_liga_o_keepalive(monkeypatch):
    # Sem keepalive, uma conexão derrubada em silêncio pelo servidor deixa o bot
    # esperando para sempre (aconteceu em 24/11: 10 horas sem gravar nada).
    import psycopg
    recebido = {}
    monkeypatch.setattr(psycopg, 'connect', lambda **opcoes: recebido.update(opcoes))
    conectar('postgresql://usuario:senha@db.exemplo.com/postgres?sslmode=verify-full')
    assert recebido['keepalives'] == 1
    assert recebido['keepalives_idle'] <= 60
    assert recebido['keepalives_interval'] <= 30


@pytest.mark.parametrize('sslmode', ['disable', 'prefer', 'require', 'verify-ca'])
def test_conexao_remota_so_aceita_verify_full(sslmode):
    # require e verify-ca criptografam, mas não conferem se o servidor é mesmo o Supabase.
    with pytest.raises(ValueError, match='verify-full'):
        conectar(f'postgresql://usuario:senha@db.exemplo.com/postgres?sslmode={sslmode}')


def test_conexao_sem_host_e_recusada():
    with pytest.raises(ValueError, match='host'):
        conectar('postgresql://usuario:senha@/postgres')


def test_conexao_remota_sem_sslmode_usa_verify_full_e_local_fica_como_esta(monkeypatch):
    import psycopg
    recebido = []
    monkeypatch.setattr(psycopg, 'connect', lambda **opcoes: recebido.append(opcoes))
    conectar('postgresql://usuario:senha@db.exemplo.com/postgres')
    conectar('postgresql://usuario:senha@127.0.0.1/postgres?sslmode=disable')
    assert recebido[0]['sslmode'] == 'verify-full'
    assert recebido[1]['sslmode'] == 'disable'
