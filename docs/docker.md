# Bot em containers e backup

Além das janelas do `iniciar-bot.ps1`, o bot pode rodar em containers. A diferença é
que eles voltam sozinhos: se o scraper ou o notifier caírem, o Docker os reinicia, e
quando o Docker Desktop abre (depois de ligar o notebook) tudo sobe de novo.

| Container | O que faz |
|---|---|
| `promo-scraper` | coleta os preços e grava avisos na fila `eventos_pendentes` |
| `promo-notifier` | lê a fila e manda as promoções ao Telegram |
| `promo-backup` | copia o banco oficial uma vez por dia para a pasta de backups |
| `promo-redis` | anti-repetição do notifier (já existia) |

A fila é sempre a do Postgres (sql/008). As variáveis vêm do mesmo `.env` da raiz.

## Subir e parar

```powershell
powershell -ExecutionPolicy Bypass -File .\iniciar-bot.ps1 -Docker
docker compose logs -f scraper notifier backup
docker compose --profile bot stop scraper notifier backup
```

Nunca rode o bot das janelas e o dos containers ao mesmo tempo: o `iniciar-bot.ps1`
recusa subir um com o outro no ar. Para trocar, feche as janelas (ou pare os
containers) antes.

Para os containers voltarem depois de reiniciar o notebook, deixe ligado no Docker
Desktop: Settings → General → "Start Docker Desktop when you sign in".

O certificado do Supabase é montado de `CERTS_DIR` (padrão `../certs`) e o
`docker/entrypoint.sh` troca o `sslrootcert` das URLs pelo caminho dentro do
container, então o `.env` continua igual para as duas formas de rodar.

**O que os containers não resolvem:** com o notebook suspenso, nada roda. Quando ele
acorda, os containers continuam de onde pararam. Se o bot ficar parado, o vigia do
GitHub avisa no Telegram (docs/alerta.md).

## Backup

Uma vez por dia o `promo-backup` roda `pg_dump` no banco oficial e guarda
`bufos-AAAAMMDD-HHMM.dump` em `BACKUP_DIR` (padrão `../backups`, fora do projeto).
Mantém os últimos 14 dias (`BACKUP_DIAS`). Ao subir, se a última cópia tiver mais de
20 h, faz uma na hora.

Configurar uma vez:

1. No SQL Editor do Supabase, rode `sql/010_usuario_backup.sql` e, num comando
   separado, `ALTER ROLE backup_leitura PASSWORD 'a senha';` (só letras e números).
2. No `.env`, preencha `BACKUP_DATABASE_URL` com `backup_leitura.<id do projeto>`, a
   senha e o mesmo host e certificado da `DATABASE_URL`.
3. Rode o `sql/010` de novo sempre que criar uma tabela nova.

Para guardar as cópias fora do notebook, aponte `BACKUP_DIR` para uma pasta do
OneDrive. Os dados são preços públicos de loja, sem dado pessoal.

### Restaurar

A cópia é feita com o `pg_dump` 17 (a versão do Supabase), então restaure com o
`pg_restore` 17 do próprio container de backup. Num banco vazio do Postgres local:

```powershell
docker exec promo-postgres createdb -U promo restaurado
docker compose --profile bot run --rm --no-deps backup sh -c 'pg_restore --no-owner --no-privileges -d "postgresql://promo:$POSTGRES_PASSWORD@postgres:5432/restaurado?sslmode=disable" /backups/bufos-AAAAMMDD-HHMM.dump'
```

Num banco sem os usuários do bot (`painel_leitura`, `scraper_bot`...), as políticas
de RLS deles dão erro e o `pg_restore` termina com "errors ignored"; os dados entram
inteiros. No Supabase, restaure com o usuário `postgres` e a URL dele.
