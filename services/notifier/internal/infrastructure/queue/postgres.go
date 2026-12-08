package queue

import (
	"context"
	"log/slog"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/Ricarte07/bot_promocoes/notifier/internal/application"
)

// ConsumidorPostgres implementa application.FonteDePromocoes sobre a tabela
// eventos_pendentes (outbox), onde o scraper grava o aviso na mesma transação
// da oferta.
//
// Cada evento é reservado por um tempo (reserva_token + reservado_ate) numa
// transação curta, enviado fora dela e só então marcado como enviado. Se o
// processo cair no meio, a reserva vence e o evento volta. Vários consumidores
// podem rodar juntos: SKIP LOCKED e o token impedem que dois enviem o mesmo.
// Toda hora vem do relógio do banco (now()), nunca do Go.
type ConsumidorPostgres struct {
	pool               *pgxpool.Pool
	log                *slog.Logger
	lote               int
	esperaSemPendentes time.Duration // pausa quando não há evento disponível
	revisao            time.Duration // quanto um evento que falhou espera antes de voltar
	tempoDeConsulta    time.Duration // limite de cada ida ao banco, além do statement_timeout
}

type OpcaoPostgres func(*ConsumidorPostgres)

func ComEsperaSemPendentes(d time.Duration) OpcaoPostgres {
	return func(c *ConsumidorPostgres) { c.esperaSemPendentes = d }
}

func NovoConsumidorPostgres(pool *pgxpool.Pool, log *slog.Logger, opcoes ...OpcaoPostgres) *ConsumidorPostgres {
	c := &ConsumidorPostgres{
		pool:               pool,
		log:                log,
		lote:               10,
		esperaSemPendentes: 5 * time.Second,
		revisao:            RevisaoPadrao,
		tempoDeConsulta:    20 * time.Second,
	}
	for _, aplicar := range opcoes {
		aplicar(c)
	}
	return c
}

type eventoReservado struct {
	id      int64
	token   string
	payload string
}

// Executar lê a tabela até o contexto ser cancelado.
func (c *ConsumidorPostgres) Executar(ctx context.Context, tratar application.Tratador) error {
	c.log.Info("consumindo promoções", "tabela", "eventos_pendentes")
	for {
		if ctx.Err() != nil {
			return ctx.Err()
		}

		reservados, err := c.reservar(ctx)
		if err != nil {
			if ctx.Err() != nil {
				return ctx.Err()
			}
			// Conexão caída: o pool descarta a conexão quebrada e abre outra na próxima volta.
			c.log.Error("falha ao ler eventos_pendentes", "erro", err)
			if !esperar(ctx, time.Second) {
				return ctx.Err()
			}
			continue
		}
		if len(reservados) == 0 {
			if !esperar(ctx, c.esperaSemPendentes) {
				return ctx.Err()
			}
			continue
		}

		for _, evento := range reservados {
			if ctx.Err() != nil {
				return ctx.Err() // os que sobraram voltam quando a reserva vencer
			}
			c.processar(ctx, evento, tratar)
		}
	}
}

// reservarDisponiveis marca um lote por 2 minutos e o devolve em ordem. A
// consulta interna segue o índice eventos_pendentes_disponiveis_idx; SKIP LOCKED
// pula as linhas que outro consumidor está reservando no mesmo instante.
const reservarDisponiveis = `
WITH reservados AS (
    UPDATE public.eventos_pendentes AS e
       SET reserva_token = gen_random_uuid(),
           reservado_ate = now() + interval '2 minutes'
      FROM (SELECT id FROM public.eventos_pendentes
             WHERE enviado_em IS NULL
               AND disponivel_em <= now()
               AND (reservado_ate IS NULL OR reservado_ate < now())
             ORDER BY disponivel_em, id
             LIMIT $1
               FOR UPDATE SKIP LOCKED) AS livres
     WHERE e.id = livres.id
 RETURNING e.id, e.reserva_token::text, e.payload::text, e.disponivel_em
)
SELECT id, reserva_token, payload FROM reservados ORDER BY disponivel_em, id`

// reservar roda sozinho, em autocommit: a transação acaba antes de qualquer envio.
func (c *ConsumidorPostgres) reservar(ctx context.Context) ([]eventoReservado, error) {
	ctx, cancelar := context.WithTimeout(ctx, c.tempoDeConsulta)
	defer cancelar()

	linhas, err := c.pool.Query(ctx, reservarDisponiveis, c.lote)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(linhas, func(linha pgx.CollectableRow) (eventoReservado, error) {
		var evento eventoReservado
		err := linha.Scan(&evento.id, &evento.token, &evento.payload)
		return evento, err
	})
}

func (c *ConsumidorPostgres) processar(ctx context.Context, evento eventoReservado, tratar application.Tratador) {
	// O payload é o mesmo JSON que o stream do Redis leva no campo "json".
	promocao, err := DecodificarEvento(map[string]any{CampoJSON: evento.payload})
	if err != nil {
		// Evento fora do contrato nunca vai ficar certo: marca e segue, como o ACK do Redis.
		c.log.Warn("evento descartado", "id", evento.id, "erro", err)
		c.descartar(ctx, evento, err)
		return
	}

	if err := tratar(ctx, promocao); err != nil {
		c.log.Error("promoção não notificada", "id", evento.id, "erro", err)
		c.adiar(ctx, evento, err)
		return
	}

	c.log.Info("promoção notificada", "id", evento.id, "loja", promocao.Loja, "produto", promocao.ProdutoID)
	c.concluir(ctx, evento)
}

func (c *ConsumidorPostgres) concluir(ctx context.Context, evento eventoReservado) {
	c.fechar(ctx, "marcar como enviado", evento, `
		UPDATE public.eventos_pendentes SET enviado_em = now()
		 WHERE id = $1 AND reserva_token = $2::uuid`)
}

// descartar grava o motivo e preenche enviado_em para o evento nunca mais ser reservado.
func (c *ConsumidorPostgres) descartar(ctx context.Context, evento eventoReservado, motivo error) {
	c.fechar(ctx, "descartar", evento, `
		UPDATE public.eventos_pendentes SET enviado_em = now(), ultimo_erro = $3
		 WHERE id = $1 AND reserva_token = $2::uuid`, motivo.Error())
}

// adiar devolve o evento para depois da revisão e libera a reserva, para ele
// não esperar também os 2 minutos dela.
func (c *ConsumidorPostgres) adiar(ctx context.Context, evento eventoReservado, motivo error) {
	c.fechar(ctx, "adiar", evento, `
		UPDATE public.eventos_pendentes
		   SET tentativas = tentativas + 1, ultimo_erro = $3,
		       disponivel_em = now() + make_interval(secs => $4),
		       reservado_ate = NULL, reserva_token = NULL
		 WHERE id = $1 AND reserva_token = $2::uuid`, motivo.Error(), c.revisao.Seconds())
}

// fechar grava o resultado de um evento reservado, só se a reserva ainda for
// deste consumidor. Não obedece ao cancelamento do ctx: uma mensagem já enviada
// precisa ser marcada mesmo com o processo encerrando, ou sairia de novo.
func (c *ConsumidorPostgres) fechar(ctx context.Context, acao string, evento eventoReservado, sql string, args ...any) {
	ctx, cancelar := context.WithTimeout(context.WithoutCancel(ctx), c.tempoDeConsulta)
	defer cancelar()

	resultado, err := c.pool.Exec(ctx, sql, append([]any{evento.id, evento.token}, args...)...)
	switch {
	case err != nil:
		// A reserva vence e o evento volta sozinho.
		c.log.Error("falha ao "+acao+" o evento", "id", evento.id, "erro", err)
	case resultado.RowsAffected() == 0:
		c.log.Warn("reserva perdida para outro consumidor; nada a "+acao, "id", evento.id)
	}
}
