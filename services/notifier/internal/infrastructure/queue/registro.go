package queue

import (
	"context"
	"errors"
	"time"

	"github.com/redis/go-redis/v9"

	"github.com/Ricarte07/bot_promocoes/notifier/internal/application"
)

// PrefixoEnviados separa no Redis as chaves de "já enviado" das demais.
const PrefixoEnviados = "enviado:"

// valorEmEnvio marca a chave enquanto a promoção está sendo enviada. Depois do
// envio, o valor vira a hora do envio.
const valorEmEnvio = "enviando"

// RegistroRedis implementa application.RegistroDeEnvios: cada promoção
// enviada vira uma chave com prazo de validade, que o próprio Redis apaga
// quando vence.
type RegistroRedis struct {
	cliente *redis.Client
}

func NovoRegistroRedis(cliente *redis.Client) *RegistroRedis {
	return &RegistroRedis{cliente: cliente}
}

// Reservar usa SET NX: conferir e marcar acontecem num comando só, então dois
// consumidores nunca reservam a mesma promoção.
func (r *RegistroRedis) Reservar(ctx context.Context, chave string, prazo time.Duration) (application.EstadoDoEnvio, error) {
	reservou, err := r.cliente.SetNX(ctx, PrefixoEnviados+chave, valorEmEnvio, prazo).Result()
	if err != nil {
		return 0, err
	}
	if reservou {
		return application.Reservado, nil
	}
	valor, err := r.cliente.Get(ctx, PrefixoEnviados+chave).Result()
	switch {
	case errors.Is(err, redis.Nil):
		// Venceu entre os dois comandos: tenta de novo na próxima volta.
		return application.EmEnvio, nil
	case err != nil:
		return 0, err
	case valor == valorEmEnvio:
		return application.EmEnvio, nil
	default:
		return application.JaEnviado, nil
	}
}

func (r *RegistroRedis) MarcarEnviado(ctx context.Context, chave string, validade time.Duration) error {
	return r.cliente.Set(ctx, PrefixoEnviados+chave, time.Now().UTC().Format(time.RFC3339), validade).Err()
}

// liberarSeEmEnvio só apaga a reserva: uma marca de enviado (de outro consumidor,
// se esta reserva já tiver vencido) fica.
var liberarSeEmEnvio = redis.NewScript(`
if redis.call("GET", KEYS[1]) == ARGV[1] then
	return redis.call("DEL", KEYS[1])
end
return 0`)

func (r *RegistroRedis) Liberar(ctx context.Context, chave string) error {
	return liberarSeEmEnvio.Run(ctx, r.cliente, []string{PrefixoEnviados + chave}, valorEmEnvio).Err()
}
