# Banco de dados

O bot guarda no PostgreSQL os produtos encontrados (inclusive os de categorias),
nome, link, preços, cupons e uma observação por coleta. O banco é também a
**memória do bot**: o primeiro preço visto de cada produto (base do desconto) e se
a promoção já foi anunciada. Sem essa memória, cada reinício reanuncia tudo.

O código usa SQL puro (`psycopg`), sem SDK do Supabase: qualquer PostgreSQL serve,
e quem escolhe é a `DATABASE_URL` do `.env`.

## Quem usa qual banco

| Banco | Onde | Para quê | Eventos |
| --- | --- | --- | --- |
| **Oficial** | Supabase (projeto "Promo Bufos", São Paulo), desde 24/11/2026 | O bot "de verdade", ligado ao Telegram, e o painel publicado | `redis` ou `postgres` (veja "Trocar o Redis pela fila no Postgres") |
| **Local** | Postgres no Docker, no notebook | Base dos testes automáticos e cópia de reserva de antes da migração | `console` |
| **Testes automáticos** | Bancos descartáveis criados a partir do local (`TEST_DATABASE_URL`) | `pytest` e testes da web; o CI usa um container próprio | — |

**Regra:** só um bot grava no banco oficial e só ele roda com `--eventos redis` ou
`--eventos postgres` (os dois levam ao Telegram). Cada banco tem a própria memória; dois bots ligados ao Telegram
mandariam a mesma promoção duas vezes. O painel publicado lê o oficial com um usuário
só-leitura (veja "Um usuário para cada função").

## Configuração inicial

Na raiz do projeto:

```bash
cp .env.example .env
python -m venv services/scraper/.venv
```

Instale as dependências do scraper (Linux/macOS e Windows/Git Bash, respectivamente):

```bash
services/scraper/.venv/bin/pip install -r services/scraper/requirements.txt
services/scraper/.venv/Scripts/pip install -r services/scraper/requirements.txt
```

Se o `.env` já existe, edite-o preservando os valores atuais; não execute `cp` por
cima. O arquivo é ignorado pelo Git. Nunca use o prefixo `NEXT_PUBLIC_` para
credenciais. Todas as variáveis estão explicadas no [`.env.example`](../.env.example).

## Postgres local (Docker)

1. No `.env`, defina `POSTGRES_PASSWORD` e use a mesma senha na `DATABASE_URL`
   (`postgresql://promo:SENHA@127.0.0.1:5432/promo`).
2. Suba o banco (e o Redis, se for usar o Telegram). O `iniciar-bot.ps1`, na raiz,
   já sobe o Redis e o bot de uma vez:

   ```bash
   docker compose up -d postgres redis
   ```

   Na **primeira** subida, com o volume vazio, o container aplica `sql/schema.sql`
   sozinho. Nas seguintes, os dados continuam no volume `postgres-dados`.
3. Confira a conexão e as tabelas (só leitura, não envia nada), em `services/scraper`:

   ```bash
   python -m interfaces.banco
   ```

A porta fica presa em `127.0.0.1`: o banco não aparece na rede da empresa.

Use `127.0.0.1`, e não `localhost`, nas URLs do banco e do Redis. No Windows,
`localhost` tenta primeiro o endereço IPv6 `::1`, onde o Docker não escuta; a
tentativa não é recusada, fica esperando, e cada conexão atrasa de 5 a 10 segundos
(ou trava, quando não há timeout).

**Recriar do zero** (apaga todos os dados e o histórico do banco local):

```bash
docker compose down -v
docker compose up -d postgres
```

Mudanças futuras no `sql/schema.sql` **não** são reaplicadas num volume que já
existe: precisam de uma migração (um `ALTER TABLE` rodado à parte) ou da recriação acima.

## Supabase (banco oficial)

1. No painel do Supabase, confira o nome e o identificador do projeto correto.
2. Em **Connect**, copie a conexão **Session pooler**, porta 5432. É a opção
   indicada para processos persistentes em redes IPv4. Use exatamente o endereço
   mostrado no painel. A conexão direta serve se a máquina tiver IPv6.
3. Troque a `DATABASE_URL` do `.env` pela do Supabase (há um exemplo comentado no
   `.env.example`), com a senha de **banco**. Codifique caracteres especiais da
   senha com percent-encoding. Baixe o certificado (CA) do Supabase, nas
   configurações de SSL do banco, e termine a URL com
   `?sslmode=verify-full&sslrootcert=/caminho/absoluto/supabase-ca.crt`. Banco
   remoto sem `verify-full` é recusado: só criptografar não confirma que o
   servidor é o verdadeiro.
4. Com Transaction pooler (6543), os prepared statements automáticos já estão
   desabilitados nos clientes Python; a transação é por produto.
5. Só o bot oficial roda com `--eventos redis`; testes e experimentos contra o
   Supabase usam `--eventos console`.

O plano gratuito pausa o projeto após 7 dias sem atividade (o bot grava a cada
rodada, então isso não acontece com ele ligado) e tem limite de espaço: confira o
uso em **Usage** no painel. Como o banco está a ~55 ms de distância, cada ida e volta
pesa no tempo da rodada; por isso o repositório junta as consultas (5 por produto).

### Criar as tabelas no Supabase sem sobrescrever nada

No SQL Editor **do projeto conferido**, execute primeiro:

```sql
select current_database(), current_user;
select table_schema, table_name
from information_schema.tables
where table_schema = 'public'
  and table_name in ('ofertas','referencias_precos','historico_precos','produtos_monitorados','eventos_pendentes');
```

Se nenhuma das cinco tabelas aparecer, execute o conteúdo de `sql/schema.sql` no
mesmo editor. Se alguma já existir, **não apague nada**: compare as colunas com o
script e prepare uma migração específica. O script roda numa única transação e
falha em vez de ignorar tabelas incompatíveis.

As quatro tabelas têm RLS habilitado, sem políticas públicas, e os privilégios de
PUBLIC, anon, authenticated e service_role são revogados. O backend usa a conexão
privada do proprietário, que trabalha com as tabelas apesar do RLS. Não há endpoint
público da Data API; a web lê no servidor e entrega só os dados do catálogo. Para
adotar um papel dedicado depois, conceda só os acessos necessários e crie políticas
para ele; não libere acesso público para corrigir uma falha.

Documentação: [conexões](https://supabase.com/docs/guides/database/connecting-to-postgres),
[RLS](https://supabase.com/docs/guides/database/postgres/row-level-security),
[pausa por inatividade](https://supabase.com/docs/guides/platform/free-project-pausing).

## Migrações

Bancos criados com um `sql/schema.sql` antigo recebem as mudanças por estes scripts,
na ordem, cada um uma vez. O `schema.sql` atual já inclui todos eles, menos os usuários (`003`, `006`, `007`, `008` e `009`), que
dependem de onde o banco roda e têm a senha definida à parte.

| Script | O que faz | No Supabase oficial |
| --- | --- | --- |
| `sql/001_ofertas_ativas.sql` | Tabela `referencias_precos` (oferta sai quando acaba o estoque) | não precisou: o banco foi criado com um `schema.sql` que já a incluía |
| `sql/002_historico_so_mudancas.sql` | Apaga linhas repetidas do histórico (opcional) | não precisou: o banco foi criado já sem repetições |
| `sql/003_painel_somente_leitura.sql` | Usuário `painel_leitura` para o painel | aplicado (senha definida no SQL Editor) |
| `sql/004_origem_do_desconto.sql` | Colunas `base_desconto` e `desconto_percentual` | aplicado |
| `sql/005_categorias.sql` | Tabela `categorias` (a lista do menu do Telegram) e coluna `categoria` em `ofertas` e `produtos_monitorados` | aplicado em 04/12/2026 |
| `sql/006_usuario_scraper.sql` | Usuário `scraper_bot`, com só o que a coleta usa (veja "Um usuário para cada função") | pendente |
| `sql/007_usuario_vigia.sql` | Usuário `vigia_leitura`, que só lê `ofertas` para o vigia externo (veja `docs/alerta.md`) | pendente |
| `sql/008_usuario_notifier.sql` | Usuário `notifier_bot`, que lê e marca os avisos de `eventos_pendentes` (`NOTIFIER_FONTE=postgres`) | pendente |
| `sql/009_vigia_le_fila.sql` | Deixa o `vigia_leitura` ver só `criado_em` e `enviado_em` de `eventos_pendentes`, para avisar quando o notifier para | pendente |

## Variáveis

| Variável | Uso |
| --- | --- |
| `POSTGRES_USER`, `POSTGRES_DB`, `POSTGRES_PASSWORD` | Usados pelo `docker compose` para criar o banco local. |
| `DATABASE_URL` | Conexão do scraper (no Supabase, com o usuário `scraper_bot`). Fora da Vercel, a web a usa quando falta a `PANEL_DATABASE_URL`. |
| `ADMIN_DATABASE_URL` | Opcional: conexão com o usuário administrador, só para `python -m interfaces.banco --importar-json` (importar endereços). Deixe comentada no dia a dia. |
| `PERSISTENCIA` | `postgres` (padrão) guarda estado e histórico; `memoria` é explicitamente temporário. |
| `FONTE_PRODUTOS` | `json` (padrão) lê `produtos.json`; `postgres` lê endereços ativos de `produtos_monitorados`. |
| `EVENTOS_TRANSPORTE` | `console` (padrão seguro), `redis` ou `postgres`. Independente da fonte e da persistência. |
| `REDIS_URL` | Obrigatória com transporte Redis; também usada pelo notifier. |
| `PANEL_DATABASE_URL` | Conexão só-leitura da web (veja "Um usuário para cada função"). **Obrigatória na Vercel**: lá, sem ela, o painel mostra a tela de falha e o log diz `SEM_PANEL_DATABASE_URL`, em vez de usar a `DATABASE_URL`. No computador, sem ela, a web usa a `DATABASE_URL`. |
| `DATABASE_CA` | Só a web, onde não há o arquivo do certificado (Vercel): o conteúdo do certificado (CA) do banco. Localmente, use `sslrootcert` na URL. |
| `CATALOG_SOURCE` | `postgres` ou `json`. **Na Vercel, precisa ser `postgres`** (sem ela, o log diz `SEM_CATALOG_SOURCE`). No computador, sem valor, a web escolhe PostgreSQL se houver `DATABASE_URL`. |
| `SCRAPER_PYTHON` | Só os testes da web: o Python do scraper, usado para gravar dados de teste. O painel em si lê o banco pelo driver `pg`. |
| `PRODUCTS_FILE` | Caminho opcional do JSON da web. O scraper usa `--produtos`. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Só o notifier; desnecessários para testar armazenamento. |
| `TEST_DATABASE_URL` | Só testes: banco separado com nome terminado em `_test` e usuário com CREATEDB. |

Scraper, notifier e web carregam o `.env` da raiz; variáveis já definidas no
ambiente (ou em `services/web/.env.local`, para a web) têm prioridade. Execute a web
dentro de `services/web/` e o notifier dentro de `services/notifier/`. Reinicie os
serviços após mudar a configuração.

## Um usuário para cada função

Cada parte do bot entra no banco com um usuário próprio, que só pode o que ela faz.
Se uma senha vazar, o estrago fica limitado ao que aquele usuário pode.

| Usuário | Quem usa | Pode | Script |
| --- | --- | --- | --- |
| `postgres` (administrador) | Só migrações, no SQL Editor, e a importação de endereços (`ADMIN_DATABASE_URL`) | Tudo | — |
| `scraper_bot` | Scraper (`DATABASE_URL`) | Ler endereços e categorias; ler e gravar ofertas, referências e histórico; pôr avisos na fila (sem ler a fila) | `sql/006_usuario_scraper.sql` |
| `notifier_bot` | Notifier com `NOTIFIER_FONTE=postgres` (`NOTIFIER_DATABASE_URL`) | Só ler e atualizar `eventos_pendentes` (reservar, marcar como enviado, guardar o erro); não cria nem apaga avisos e não vê as outras tabelas | `sql/008_usuario_notifier.sql` |
| `painel_leitura` | Painel (`PANEL_DATABASE_URL`) | Só ler ofertas e histórico; o banco recusa qualquer escrita, mesmo com o "só leitura" da sessão desligado | `sql/003_painel_somente_leitura.sql` |

O teste `services/scraper/tests/test_permissoes.py` prova isso num banco descartável:
cada usuário faz o que pode (o scraper roda uma coleta inteira) e é recusado no que
não pode (ler a fila, apagar tabelas, escrever pelo painel).

**As senhas não ficam no projeto.** Os scripts criam o usuário sem senha. Para criar
(ou trocar) a senha, no SQL Editor do Supabase:

1. Rode o script do usuário (`003` ou `006`) uma vez.
2. Num comando separado, que não é salvo em lugar nenhum, defina a senha (forte, só
   letras e números): `ALTER ROLE scraper_bot PASSWORD 'a senha';`
3. Pelo Session pooler do Supabase, o usuário fica `<usuário>.<id do projeto>` (o
   mesmo sufixo de `postgres.<id>`). Atualize a URL correspondente:
   - `scraper_bot`: `DATABASE_URL` no `.env` da raiz; depois reinicie o bot e confira
     com `python -m interfaces.banco` (a fila de avisos aparece "sem permissão de
     leitura", o que é esperado);
   - `painel_leitura`: `PANEL_DATABASE_URL` no `.env` e na Vercel (sem `sslrootcert`),
     e faça um Redeploy.

Para desfazer, volte a URL antiga; os usuários podem continuar existindo.

## Executar sem enviar notificações

Dentro de `services/scraper`, com o `.venv` ativo (`source .venv/bin/activate`, ou
`source .venv/Scripts/activate` no Git Bash):

```bash
# Só consulta tabelas e mostra contagens. Valida a conexão configurada.
python -m interfaces.banco
# Coleta real e grava no banco; promoções aparecem só no terminal.
python -m interfaces.agendador --persistencia postgres --eventos console --uma-vez
```

Não inicie o notifier para esse teste. O console mantém o estado da promoção: uma
promoção exibida nele não será reenviada só por mudar depois para Redis.

Os endereços e categorias podem continuar em `produtos.json`. Para usar o cadastro
no banco:

```bash
python -m interfaces.banco --importar-json
python -m interfaces.agendador --fonte-produtos postgres --eventos console --uma-vez
```

A importação atualiza tipo, páginas e categoria dos endereços já cadastrados,
preserva `ativo` e não apaga os ausentes do JSON. Para acrescentar uma listagem pelo SQL:

```sql
insert into public.produtos_monitorados (loja,url,tipo,paginas,categoria)
values ('kabum','https://www.kabum.com.br/hardware','listagem',2,'placas-de-video')
on conflict (loja,url) do nothing;
```

### Categorias

A tabela `categorias` é a lista única dos tipos de produto: o menu de escolha do
Telegram é montado a partir dela, na ordem da coluna `ordem`. Cada endereço do
`produtos.json` diz a sua (`"categoria": "consoles"`), e todo produto visto ali grava
essa categoria em `ofertas.categoria`. Se o mesmo produto aparece em duas listagens,
fica a da última coleta.

`ofertas.categoria` não tem chave estrangeira de propósito: uma categoria que não está
na tabela não derruba a rodada. Na partida, o scraper confere e avisa no log. Para criar
uma categoria nova:

```sql
insert into public.categorias (slug, nome, ordem) values ('cadeiras', 'Cadeiras', 130);
```

Cada produto encontrado numa categoria vira uma linha de `ofertas` e novas linhas de
histórico. Produtos coletados continuam no catálogo mesmo se a categoria for
desativada; a data informa quando foram vistos pela última vez.

O histórico guarda **mudanças, não coletas**: uma linha nova só quando preço, "de",
preço final ou cupom mudam. A última vez que o produto foi visto fica em
`ofertas.atualizada_em`, e o gráfico do painel vai até ela. Assim o volume cresce com
as mudanças de preço, não com o número de rodadas. Para compactar um histórico gravado
antes disso, rode `sql/002_historico_so_mudancas.sql` uma vez, com o scraper parado
(opcional: apaga só as linhas repetidas).

Quando a loja confirma que o produto está sem estoque, a linha de `ofertas` é removida;
o histórico fica, e o preço de referência continua guardado em `referencias_precos`,
para que o produto, ao voltar, seja comparado com o mesmo preço. Em bancos criados antes
dessa tabela, aplique `sql/001_ofertas_ativas.sql` uma vez, com o scraper parado.

Modo local sem banco nem Redis (a memória se perde ao encerrar):

```bash
# services/scraper
python -m interfaces.agendador --persistencia memoria --fonte-produtos json --eventos console --uma-vez
# services/web (outro terminal)
CATALOG_SOURCE=json npm run dev
```

Falha no PostgreSQL encerra a coleta com erro, sem trocar para memória em silêncio.
A web mostra erro de leitura, sem trocar a fonte nem exibir credenciais.

## Escolher a entrega dos eventos

```bash
# services/scraper
python -m interfaces.agendador --eventos console --uma-vez
python -m interfaces.agendador --eventos redis --uma-vez
python -m interfaces.agendador --eventos postgres --persistencia postgres --uma-vez
```

`console` não envia nada. `redis` publica no stream `promocoes`. `postgres` grava o
aviso em `eventos_pendentes`, na mesma transação da oferta, e exige persistência
PostgreSQL. O notifier lê de um ou de outro conforme `NOTIFIER_FONTE` (`redis`, o
padrão, ou `postgres`), e as duas pontas precisam bater: com uma em `redis` e a outra
em `postgres`, nenhuma promoção chega ao Telegram (os avisos ficam guardados, sem se
perder). O `iniciar-bot.ps1` escolhe as duas numa variável só, `$fila`; com
`$fila = 'postgres'`, ele nem sobe o bot se o `.env` não tiver a `NOTIFIER_DATABASE_URL`. O notifier
usa o Redis nas duas fontes, para não repetir promoções.

A referência inicial, o preço final anterior e `em_promocao` são recuperados antes
de cada coleta; carregar o banco não gera evento. O bloqueio por produto também
protege a primeira inserção contra coletores concorrentes. O histórico registra
cada observação, mesmo quando o preço não muda.

## Testes com PostgreSQL

Na pasta `services/scraper`, `pytest -q` roda tudo; sem `TEST_DATABASE_URL`, os
testes de integração com PostgreSQL ficam pulados. Para rodá-los no Postgres do
Docker, crie uma vez o banco base de testes:

```bash
docker exec promo-postgres createdb -U promo bot_promocoes_test
export TEST_DATABASE_URL='postgresql://promo:SENHA@127.0.0.1:5432/bot_promocoes_test?sslmode=disable'
pytest -q
```

Cada teste cria um banco de nome aleatório, aplica o SQL e remove **só esse banco**
no final; nenhuma tabela do banco oficial é tocada. O usuário precisa de CREATEDB e,
para o teste de permissões, CREATEROLE (o usuário do container tem os dois). Nunca
aponte `TEST_DATABASE_URL` para o banco oficial (o Supabase).

Na pasta `services/web`, com o mesmo `TEST_DATABASE_URL`:

```bash
export SCRAPER_PYTHON='../scraper/.venv/bin/python'   # Git Bash: ../scraper/.venv/Scripts/python.exe
node --experimental-strip-types --test tests/*.test.mjs
```

O teste da web grava um produto pelo caso de uso Python num banco descartável e
confere a leitura pelo painel. O CI (`.github/workflows/ci.yml`) roda tudo isso
num Postgres próprio a cada PR.

## Trocar o Redis pela fila no Postgres

Com `--eventos redis`, o aviso é publicado no Redis no meio da transação da oferta: se
o commit falhar depois, sai no Telegram uma promoção que não ficou no banco. Com
`--eventos postgres`, oferta, histórico e aviso são gravados juntos ou nada é gravado,
e o notifier lê a tabela (`services/notifier/internal/infrastructure/queue/postgres.go`):

1. Reserva até 10 avisos disponíveis numa consulta só (`FOR UPDATE SKIP LOCKED`), com
   um `reserva_token` novo, por 2 minutos. A transação termina antes do envio.
2. Envia pelo mesmo caminho do Redis: anti-repetição e Telegram.
3. Marca `enviado_em` só se o token da reserva ainda for dele.
4. Se o envio falhar: soma `tentativas`, guarda `ultimo_erro` e devolve o aviso para
   daqui a 1 minuto, sem espera crescente. Na 60ª falha seguida (cerca de 1 hora), o
   aviso é descartado: `enviado_em` é preenchido e `ultimo_erro` começa com
   `descartado após 60 tentativas:`, para um erro permanente (chat inválido, bot fora
   do grupo) não voltar a cada minuto para sempre. O log mostra `tentativas esgotadas`.
5. Aviso fora do contrato: guarda o motivo, preenche `enviado_em` e segue.
6. Fila vazia: espera 5 s. Banco fora: tenta de novo a cada 1 s, sem derrubar o processo.

O notifier entra com o usuário `notifier_bot` (`sql/008_usuario_notifier.sql`), pela
`NOTIFIER_DATABASE_URL`, que é separada da `DATABASE_URL` do scraper.

### Como trocar

1. No SQL Editor do Supabase, rode `sql/008_usuario_notifier.sql` e, num comando
   separado, `ALTER ROLE notifier_bot PASSWORD 'a senha';`.
2. No `.env`, preencha `NOTIFIER_DATABASE_URL` com `notifier_bot.<id do projeto>`, a
   senha nova e o mesmo host e certificado da `DATABASE_URL`. Use o caminho completo
   no `sslrootcert`: o notifier roda em outra pasta, e um caminho relativo não seria
   encontrado.
3. Confira se há avisos antigos na tabela, de testes com `--eventos postgres`. Na
   troca, o notifier mandaria todos ao grupo:
   ```sql
   SELECT count(*), min(criado_em) FROM public.eventos_pendentes WHERE enviado_em IS NULL;
   ```
   Para descartar os que não devem sair:
   ```sql
   UPDATE public.eventos_pendentes SET enviado_em = now(), ultimo_erro = 'descartado antes da troca'
    WHERE enviado_em IS NULL;
   ```
4. Com o bot rodando no Redis, espere o stream esvaziar.
   `docker exec promo-redis redis-cli XINFO GROUPS promocoes` deve mostrar `pending`
   **e** `lag` em 0. O `XPENDING` sozinho não basta: ele não conta mensagens que o
   notifier ainda não leu.
5. Feche scraper e notifier e inicie de novo com `$fila = 'postgres'` no
   `iniciar-bot.ps1` (ou, sem o script, `--eventos postgres` no scraper e
   `NOTIFIER_FONTE=postgres` no `.env`).
6. No log do notifier deve aparecer `consumindo promoções tabela=eventos_pendentes`, e
   não pode aparecer `falha ao ler eventos_pendentes`. `permission denied` quer dizer
   que o passo 1 faltou ou que a URL é a do `scraper_bot`. `stream=promocoes` quer dizer
   que o notifier ainda lê o Redis.

Para acompanhar a fila:

```sql
SELECT count(*) FILTER (WHERE enviado_em IS NULL)                    AS na_fila,
       count(*) FILTER (WHERE enviado_em IS NULL AND tentativas > 0) AS falhando,
       max(ultimo_erro) FILTER (WHERE enviado_em IS NULL)            AS erro_recente
  FROM public.eventos_pendentes;
```

Para voltar ao Redis: feche o scraper, espere `na_fila` chegar a 0 e inicie de novo com
`$fila = 'redis'`.

A anti-repetição reserva a promoção no Redis com `SET NX` antes de enviar (conferir e
marcar num comando só): dois notifiers com a mesma promoção nunca enviam os dois. Se o
envio falha, a reserva é desfeita; se o processo cai, ela vence em 5 minutos. Depois de
o Telegram aceitar, a reserva vira a marca de enviado, válida por 7 dias. Se o processo cair
entre o envio e a marcação do aviso, o aviso volta e é barrado. Só uma queda nos
milissegundos entre o Telegram aceitar e o registro pode repetir uma mensagem: **não há
garantia de entrega sem duplicações**, nem no Redis nem no Postgres.
