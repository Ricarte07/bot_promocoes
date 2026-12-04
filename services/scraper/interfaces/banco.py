"""Verificação somente leitura e importação explícita dos endereços JSON; não envia avisos."""

import argparse
import os

import psycopg
from psycopg import sql

from interfaces.agendador import ARQUIVO_PADRAO, ENV_PADRAO, carregar_dotenv
from infrastructure.persistencia.postgres import conectar
from infrastructure.persistencia.produtos_json import FonteDeProdutosJson


def main():
    carregar_dotenv(ENV_PADRAO)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--importar-json', action='store_true')
    parser.add_argument('--produtos', default=ARQUIVO_PADRAO)
    opcoes = parser.parse_args()
    # O scraper_bot (sql/006_usuario_scraper.sql) só lê a lista de endereços: importar
    # exige o usuário administrador, numa variável separada que fica fora do uso diário.
    url = os.environ.get('DATABASE_URL', '')
    if opcoes.importar_json:
        url = os.environ.get('ADMIN_DATABASE_URL') or url
    with conectar(url) as conexao:
        if opcoes.importar_json:
            try:
                importar(conexao, opcoes.produtos)
            except psycopg.errors.InsufficientPrivilege:
                raise SystemExit(
                    'Importar endereços exige o usuário administrador: defina ADMIN_DATABASE_URL '
                    '(veja .env.example). Nada foi importado.'
                ) from None
        # Consultas fixas; nenhuma credencial ou payload é exibido.
        for tabela in ('produtos_monitorados', 'ofertas', 'referencias_precos',
                       'historico_precos', 'eventos_pendentes', 'categorias'):
            try:
                total = conexao.execute(sql.SQL('SELECT count(*) AS total FROM public.{}').format(
                    sql.Identifier(tabela))).fetchone()['total']
            except psycopg.errors.InsufficientPrivilege:
                # Esperado com o scraper_bot na fila de avisos: ele só grava nela.
                print(f'{tabela}: sem permissão de leitura para este usuário')
                continue
            print(f'{tabela}: {total}')
        print('Conexão PostgreSQL e tabelas verificadas. Nenhum aviso enviado.')


def importar(conexao, arquivo):
    with conexao.transaction():
        for produto in FonteDeProdutosJson(arquivo).listar():
            conexao.execute(
                """INSERT INTO public.produtos_monitorados (loja,url,tipo,paginas,categoria)
                VALUES (%s,%s,%s,%s,%s) ON CONFLICT (loja,url) DO UPDATE
                SET tipo=EXCLUDED.tipo,paginas=EXCLUDED.paginas,categoria=EXCLUDED.categoria""",
                (produto.loja, produto.url, produto.tipo, produto.paginas, produto.categoria),
            )


if __name__ == '__main__':
    try:
        main()
    except Exception:
        raise SystemExit('Verificação falhou: confira DATABASE_URL, SSL, permissões e sql/schema.sql. Nenhuma credencial foi exibida.') from None
