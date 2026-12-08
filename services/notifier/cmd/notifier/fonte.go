package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"strings"

	"github.com/redis/go-redis/v9"

	"github.com/Ricarte07/bot_promocoes/notifier/internal/application"
	"github.com/Ricarte07/bot_promocoes/notifier/internal/infrastructure/queue"
)

// De onde vêm as promoções. Em qualquer uma o Redis continua necessário:
// a anti-repetição (NovoRegistroRedis) mora lá.
const (
	fonteRedis    = "redis"    // stream "promocoes" (padrão)
	fontePostgres = "postgres" // tabela eventos_pendentes (outbox)
)

// lerFonte lê NOTIFIER_FONTE e, para o Postgres, NOTIFIER_DATABASE_URL. Não usa
// a DATABASE_URL: o .env é compartilhado e aquela é do usuário do scraper.
func lerFonte() (fonte, bancoURL string, err error) {
	fonte = strings.ToLower(strings.TrimSpace(os.Getenv("NOTIFIER_FONTE")))
	switch fonte {
	case "", fonteRedis:
		return fonteRedis, "", nil
	case fontePostgres:
		bancoURL = os.Getenv("NOTIFIER_DATABASE_URL")
		if bancoURL == "" {
			return fonte, "", errors.New("NOTIFIER_FONTE=postgres: defina NOTIFIER_DATABASE_URL")
		}
		return fonte, bancoURL, nil
	default:
		return fonte, "", fmt.Errorf("NOTIFIER_FONTE %q: use redis ou postgres", fonte)
	}
}

// montarFonte devolve a fonte escolhida e o que fechar ao sair. O erro já vem
// sem a URL nem a senha do banco.
func montarFonte(ctx context.Context, cfg config, cliente *redis.Client, log *slog.Logger) (application.FonteDePromocoes, func(), error) {
	if cfg.fonte != fontePostgres {
		return queue.NovoConsumidor(cliente, log), func() {}, nil
	}
	pool, err := queue.ConectarPostgres(ctx, cfg.bancoURL)
	if err != nil {
		return nil, nil, errors.New(erroRedisSemSegredos(err, cfg.bancoURL))
	}
	return queue.NovoConsumidorPostgres(pool, log), pool.Close, nil
}
