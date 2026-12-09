package application

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"time"

	"github.com/Ricarte07/bot_promocoes/notifier/internal/domain"
)

// ValidadePadraoIdempotencia é por quanto tempo a mesma promoção, pelo mesmo
// preço e cupom, não é anunciada de novo. Depois disso, se continuar valendo,
// o grupo é lembrado.
const ValidadePadraoIdempotencia = 7 * 24 * time.Hour

// PrazoPadraoDeEnvio é quanto dura a reserva de uma promoção enquanto ela é
// enviada. Cobre a pausa entre mensagens e as esperas pedidas pelo Telegram;
// se o processo cair no meio, a reserva vence e a promoção pode sair depois.
const PrazoPadraoDeEnvio = 5 * time.Minute

// EstadoDoEnvio é o resultado de RegistroDeEnvios.Reservar.
type EstadoDoEnvio int

const (
	Reservado EstadoDoEnvio = iota // ninguém enviou: a vez é de quem reservou
	JaEnviado                      // saiu dentro da validade
	EmEnvio                        // outro consumidor reservou e ainda não terminou
)

// ErrEmEnvio devolve o evento para depois: se o outro envio falhar, este
// é que vai mandar a promoção.
var ErrEmEnvio = errors.New("a mesma promoção está sendo enviada por outro consumidor")

// RegistroDeEnvios é a porta onde o notifier lembra o que já mandou.
type RegistroDeEnvios interface {
	// Reservar marca a chave como "em envio" por prazo, numa operação só, e
	// apenas se ela ainda não existir (SET NX no Redis). Dois consumidores com
	// a mesma promoção nunca recebem Reservado ao mesmo tempo.
	Reservar(ctx context.Context, chave string, prazo time.Duration) (EstadoDoEnvio, error)
	// MarcarEnviado troca a reserva pela marca de enviado, com a validade cheia.
	MarcarEnviado(ctx context.Context, chave string, validade time.Duration) error
	// Liberar desfaz a reserva de um envio que falhou.
	Liberar(ctx context.Context, chave string) error
}

// NotificadorIdempotente é um Decorator: embrulha outro Notificador e garante
// que a mesma promoção não seja enviada duas vezes dentro da validade, mesmo
// que o evento chegue repetido (scraper reiniciado, mensagem reentregue pelo
// Redis depois de uma queda) ou que dois notifiers peguem a mesma promoção.
// O Notificador embrulhado não muda nada.
//
// Limite conhecido: se o processo cair entre o envio e a marcação, a reserva
// vence e a mensagem pode sair de novo. A API do Telegram não aceita chave de
// idempotência, então essa janela não tem como fechar.
type NotificadorIdempotente struct {
	proximo  Notificador
	registro RegistroDeEnvios
	validade time.Duration
	prazo    time.Duration
	log      *slog.Logger
}

func NovoNotificadorIdempotente(
	proximo Notificador, registro RegistroDeEnvios, validade time.Duration, log *slog.Logger,
) *NotificadorIdempotente {
	return &NotificadorIdempotente{
		proximo: proximo, registro: registro, validade: validade, prazo: PrazoPadraoDeEnvio, log: log,
	}
}

func (n *NotificadorIdempotente) Notificar(ctx context.Context, promocao domain.Promocao) error {
	chave := promocao.ChaveIdempotencia()

	estado, err := n.registro.Reservar(ctx, chave, n.prazo)
	if err != nil {
		// Sem saber se já foi, não envia: a mensagem fica pendente e é tentada depois.
		return fmt.Errorf("consultar envios anteriores: %w", err)
	}
	switch estado {
	case JaEnviado:
		n.log.Info("promoção já anunciada; repetição ignorada", "chave", chave)
		return nil
	case EmEnvio:
		return ErrEmEnvio
	}

	if err := n.proximo.Notificar(ctx, promocao); err != nil {
		// A mensagem não saiu: sem liberar, a próxima tentativa esperaria o prazo.
		if errLiberar := n.registro.Liberar(context.WithoutCancel(ctx), chave); errLiberar != nil {
			n.log.Warn("reserva não liberada; vence sozinha", "chave", chave, "erro", errLiberar)
		}
		return err
	}

	if err := n.registro.MarcarEnviado(context.WithoutCancel(ctx), chave, n.validade); err != nil {
		// A mensagem já saiu. Devolver erro deixaria ela pendente e ela seria
		// enviada de novo, que é justamente o que este Decorator evita.
		n.log.Warn("enviada, mas não registrada; uma repetição pode passar", "chave", chave, "erro", err)
	}
	return nil
}
