# Alerta de bot parado

Duas camadas, porque um programa desligado não consegue avisar que parou.

## 1. No scraper: rodadas com erro

Quando 2 rodadas seguidas falham (banco fora, internet caiu), o scraper manda
"⚠️ 2 rodadas seguidas do scraper falharam" no Telegram. Quando uma rodada volta
a dar certo, manda "✅ voltou". Se o processo encerrar com erro, manda "🛑".
Uma mensagem por problema: as novas tentativas a cada minuto não repetem o aviso.

| Variável | Padrão | Para quê |
|---|---|---|
| `ALERTA_TELEGRAM` | `1` | `0` desliga |
| `ALERTA_FALHAS_SEGUIDAS` | `2` | quantas falhas seguidas disparam o aviso |
| `TELEGRAM_ALERTA_CHAT_ID` | `TELEGRAM_CHAT_ID` | outro chat só para alertas (ex.: equipe) |

O texto leva só o tipo do erro, nunca a mensagem (pode conter DSN e senha).

## 2. Vigia externo: bot parado de vez

Notebook desligado, em suspensão ou janela fechada: o scraper não roda, então
não avisa. O workflow `.github/workflows/vigia.yml` roda no GitHub a cada 30 min,
lê a hora da última coleta (`max(ofertas.atualizada_em)`) com o usuário
`vigia_leitura` (sql/007), que só lê `ofertas`, e avisa quando passa de 90 min. Enquanto seguir parado,
repete o aviso a cada 6 h. Não guarda estado: decide só pelo atraso.

Com a fila no Postgres (`NOTIFIER_FONTE=postgres`), um notifier parado não atrasa a
coleta: o scraper segue gravando avisos em `eventos_pendentes` e ninguém os manda. Por
isso o vigia também olha o aviso mais antigo ainda não enviado e avisa quando ele espera
há mais de 30 min, com a mesma regra de lembrete. Para ler a fila, o `vigia_leitura`
precisa do `sql/009_vigia_le_fila.sql` (só as colunas `criado_em` e `enviado_em`); sem
ele, o vigia confere só a coleta e diz no log que falta o script.

### Configurar (uma vez)

GitHub → Settings → Secrets and variables → Actions → **New repository secret**:

| Segredo | Valor |
|---|---|
| `VIGIA_DATABASE_URL` | DSN do usuário `vigia_leitura` (rode `sql/007_usuario_vigia.sql`, defina a senha e rode `sql/009_vigia_le_fila.sql`) |
| `DATABASE_CA` | o conteúdo do certificado do Supabase (o mesmo da Vercel) |
| `TELEGRAM_BOT_TOKEN` | token do bot |
| `TELEGRAM_CHAT_ID` | chat que recebe o alerta |

Opcional, em **Variables**: `VIGIA_LIMITE_MINUTOS` (90), `VIGIA_FILA_LIMITE_MINUTOS` (30),
`VIGIA_LEMBRETE_HORAS` (6).

Teste: aba **Actions → Vigia do bot → Run workflow** (com "teste" marcado) manda
"🧪 teste do vigia" com o atraso atual.

Se o vigia não conseguir ler o banco, a execução falha e o GitHub manda e-mail
ao dono do repositório. O GitHub pausa agendamentos em repositórios sem commits
há 60 dias; se acontecer, reative na aba Actions.

### Rodar no computador

```
cd services/scraper
VIGIA_DATABASE_URL=... TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... python -m interfaces.vigia --teste
```
