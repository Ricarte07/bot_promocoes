# notifier

Lê as promoções que o scraper publica e manda para o Telegram. A fonte vem de
`NOTIFIER_FONTE`: o Redis (padrão) ou a tabela `eventos_pendentes` do Postgres.

```
Redis Stream `promocoes`        ->  queue.Consumidor          \
                                                                ->  NotificarPromocao  ->  telegram.Cliente
Postgres `eventos_pendentes`    ->  queue.ConsumidorPostgres  /
```

- `internal/domain`: o que é uma promoção para o notifier.
- `internal/application`: caso de uso e as duas portas, fonte de promoções e notificador.
- `internal/infrastructure/queue`: os dois consumidores (Redis Streams e
  `eventos_pendentes`), a conexão com o Postgres e a decodificação do contrato de
  `docs/evento-promocao.md`, a mesma para as duas fontes.
- `internal/infrastructure/telegram`: envio pela Bot API com `net/http`.
- `cmd/notifier`: lê a configuração e liga as peças.

## Configurar o Telegram

1. No Telegram, fale com o `@BotFather`, mande `/newbot` e siga as perguntas.
   Ele devolve o token, algo como `123456789:AAH...`. Esse é o `TELEGRAM_BOT_TOKEN`.
2. Abra uma conversa com o bot recém-criado e mande qualquer mensagem.
3. No navegador, abra `https://api.telegram.org/bot<TOKEN>/getUpdates`, trocando
   `<TOKEN>` pelo token. Na resposta, o campo `"chat":{"id":...}` é o
   `TELEGRAM_CHAT_ID`. Para um grupo ou canal, adicione o bot nele antes e o id
   vem negativo.
4. Copie `.env.example` para `.env` na raiz do projeto e preencha os dois valores.
5. Opcional: `TELEGRAM_INTERVALO_SEGUNDOS` define a pausa mínima entre duas
   mensagens, em segundos. O padrão, 1.1, é o limite do Telegram para o mesmo
   chat; valores maiores espaçam as notificações, e as que ainda não saíram
   ficam guardadas na fila enquanto esperam.

## Escolher a fonte

- `NOTIFIER_FONTE=redis` (padrão): lê o stream `promocoes`. O scraper roda com
  `--eventos redis`.
- `NOTIFIER_FONTE=postgres`: lê a tabela `eventos_pendentes`, gravada pelo scraper na
  mesma transação da oferta. O scraper roda com `--eventos postgres`, e
  `NOTIFIER_DATABASE_URL` aponta o banco, com o usuário `notifier_bot`
  (`sql/008_usuario_notifier.sql`). Banco remoto exige `sslmode=verify-full` com
  `sslrootcert`.

As duas pontas precisam bater; o `iniciar-bot.ps1` escolhe as duas numa variável só.
O Redis é usado nas duas fontes, para a anti-repetição. Para fazer a troca, siga
"Trocar o Redis pela fila no Postgres" em `docs/banco.md`.

## Rodar

Dentro de `services/notifier`:

```bash
go test ./...                  # testes, sem precisar de Redis nem de Telegram
go run ./cmd/notifier -testar  # manda uma mensagem de teste e sai
go run ./cmd/notifier          # consome a fonte escolhida até Ctrl+C
```

O Redis vem do `docker-compose.yml` na raiz: `docker compose up -d`. Os testes do
consumidor Postgres precisam de um banco de verdade: defina `TEST_DATABASE_URL` (a
mesma dos testes do scraper). Sem ela, eles são pulados.

## Comportamento em falhas

- Mensagem fora do contrato é descartada com aviso no log, para não travar as seguintes.
- Se o Telegram falhar, a mensagem fica pendente e é tentada de novo depois de
  1 minuto, sem precisar reiniciar o notifier. Uma pendente que continua
  falhando não trava a leitura das seguintes. No Redis, na partida, o que ficou
  pendente da execução anterior é tentado antes das novas.
- A mesma promoção (loja, produto, preço final e cupom) não é enviada duas vezes
  em 7 dias, mesmo que o evento chegue repetido. Isso fica num Decorator
  (`application.NotificadorIdempotente`) em volta do cliente do Telegram, com as
  chaves `enviado:*` no Redis. Se o preço cair ou o cupom mudar, é outra promoção.
  A promoção é reservada com `SET NX` antes do envio (conferir e marcar num comando
  só), então dois notifiers não mandam a mesma; a reserva é desfeita se o envio
  falhar e vence sozinha em 5 minutos se o processo cair.
- No Redis, o consumer group é criado a partir das mensagens novas: promoções
  publicadas antes do primeiro `go run` não são enviadas.
- No Postgres, cada aviso é reservado por 2 minutos antes do envio. Se o notifier cair
  no meio, a reserva vence e o aviso volta. Dois notifiers juntos não mandam o mesmo
  aviso. Se a conexão com o banco cair, ele tenta de novo a cada segundo, sem parar.
- No Postgres, um aviso que falha 60 vezes seguidas (cerca de 1 hora) é descartado:
  `enviado_em` é preenchido e `ultimo_erro` começa com `descartado após 60 tentativas:`.
  Assim um erro permanente, como um `TELEGRAM_CHAT_ID` inválido, não volta para sempre.
