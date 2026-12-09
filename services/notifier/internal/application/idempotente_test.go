package application

import (
	"context"
	"errors"
	"io"
	"log/slog"
	"testing"
	"time"
)

type registroFalso struct {
	enviados     map[string]time.Duration
	emEnvio      map[string]time.Duration
	erroConsulta error
	erroMarcar   error
	liberadas    []string
}

func novoRegistroFalso() *registroFalso {
	return &registroFalso{enviados: map[string]time.Duration{}, emEnvio: map[string]time.Duration{}}
}

func (r *registroFalso) Reservar(_ context.Context, chave string, prazo time.Duration) (EstadoDoEnvio, error) {
	if r.erroConsulta != nil {
		return 0, r.erroConsulta
	}
	if _, ok := r.enviados[chave]; ok {
		return JaEnviado, nil
	}
	if _, ok := r.emEnvio[chave]; ok {
		return EmEnvio, nil
	}
	r.emEnvio[chave] = prazo
	return Reservado, nil
}

func (r *registroFalso) MarcarEnviado(_ context.Context, chave string, validade time.Duration) error {
	if r.erroMarcar != nil {
		return r.erroMarcar
	}
	delete(r.emEnvio, chave)
	r.enviados[chave] = validade
	return nil
}

func (r *registroFalso) Liberar(_ context.Context, chave string) error {
	delete(r.emEnvio, chave)
	r.liberadas = append(r.liberadas, chave)
	return nil
}

func idempotente(proximo Notificador, registro RegistroDeEnvios) *NotificadorIdempotente {
	return NovoNotificadorIdempotente(proximo, registro, ValidadePadraoIdempotencia,
		slog.New(slog.NewTextHandler(io.Discard, nil)))
}

func TestPrimeiraVezEnviaEMarcaPorSeteDias(t *testing.T) {
	telegram, registro := &notificadorFalso{}, novoRegistroFalso()
	p := promocaoValida()

	if err := idempotente(telegram, registro).Notificar(context.Background(), p); err != nil {
		t.Fatalf("erro inesperado: %v", err)
	}

	if len(telegram.recebidas) != 1 {
		t.Fatalf("deveria enviar uma vez, enviou %d", len(telegram.recebidas))
	}
	if validade := registro.enviados[p.ChaveIdempotencia()]; validade != 7*24*time.Hour {
		t.Errorf("deveria marcar por 7 dias, marcou por %v", validade)
	}
}

func TestMesmaPromocaoRepetidaNaoEEnviadaDeNovo(t *testing.T) {
	telegram, registro := &notificadorFalso{}, novoRegistroFalso()
	decorado := idempotente(telegram, registro)
	p := promocaoValida()

	for range 3 {
		if err := decorado.Notificar(context.Background(), p); err != nil {
			t.Fatalf("erro inesperado: %v", err)
		}
	}

	if len(telegram.recebidas) != 1 {
		t.Errorf("três eventos iguais deveriam gerar 1 mensagem, geraram %d", len(telegram.recebidas))
	}
}

func TestPrecoMenorEAnunciadoDeNovo(t *testing.T) {
	telegram, registro := &notificadorFalso{}, novoRegistroFalso()
	decorado := idempotente(telegram, registro)
	p := promocaoValida()
	_ = decorado.Notificar(context.Background(), p)

	p.PrecoFinal = "850.00"
	_ = decorado.Notificar(context.Background(), p)

	if len(telegram.recebidas) != 2 {
		t.Errorf("uma queda de preço é outra promoção e deveria ser enviada, foram %d", len(telegram.recebidas))
	}
}

func TestFalhaNoEnvioNaoMarcaEDevolveErro(t *testing.T) {
	telegram, registro := &notificadorFalso{erro: errors.New("telegram fora")}, novoRegistroFalso()

	err := idempotente(telegram, registro).Notificar(context.Background(), promocaoValida())

	if err == nil {
		t.Fatal("o erro do envio deveria subir para a mensagem ficar pendente")
	}
	if len(registro.enviados) != 0 {
		t.Error("o que não saiu não pode ser marcado como enviado")
	}
	if len(registro.liberadas) != 1 || len(registro.emEnvio) != 0 {
		t.Error("a reserva deveria ser liberada para a próxima tentativa não esperar o prazo")
	}
}

func TestPromocaoEmEnvioPorOutroConsumidorVoltaParaDepois(t *testing.T) {
	telegram, registro := &notificadorFalso{}, novoRegistroFalso()
	p := promocaoValida()
	registro.emEnvio[p.ChaveIdempotencia()] = PrazoPadraoDeEnvio

	err := idempotente(telegram, registro).Notificar(context.Background(), p)

	if !errors.Is(err, ErrEmEnvio) {
		t.Errorf("esperava ErrEmEnvio para o evento voltar depois, veio %v", err)
	}
	if len(telegram.recebidas) != 0 {
		t.Error("não pode enviar o que outro consumidor está enviando")
	}
}

func TestReservaUsaOPrazoDeEnvio(t *testing.T) {
	telegram := &notificadorFalso{erro: errors.New("telegram fora")}
	registro := novoRegistroFalso()
	p := promocaoValida()
	// Liberar apaga a reserva; para ver o prazo, um registro que só guarda.
	guarda := &registroQueGuardaOPrazo{registroFalso: registro}

	_ = idempotente(telegram, guarda).Notificar(context.Background(), p)

	if guarda.prazo != PrazoPadraoDeEnvio {
		t.Errorf("reservou por %v, esperava %v", guarda.prazo, PrazoPadraoDeEnvio)
	}
}

type registroQueGuardaOPrazo struct {
	*registroFalso
	prazo time.Duration
}

func (r *registroQueGuardaOPrazo) Reservar(ctx context.Context, chave string, prazo time.Duration) (EstadoDoEnvio, error) {
	r.prazo = prazo
	return r.registroFalso.Reservar(ctx, chave, prazo)
}

func TestSemConseguirConsultarNaoEnvia(t *testing.T) {
	telegram, registro := &notificadorFalso{}, novoRegistroFalso()
	registro.erroConsulta = errors.New("redis fora")

	err := idempotente(telegram, registro).Notificar(context.Background(), promocaoValida())

	if err == nil || len(telegram.recebidas) != 0 {
		t.Errorf("sem saber se já foi enviada, não deveria enviar (erro=%v, enviadas=%d)", err, len(telegram.recebidas))
	}
}

func TestFalhaAoMarcarDepoisDeEnviarNaoDevolveErro(t *testing.T) {
	telegram, registro := &notificadorFalso{}, novoRegistroFalso()
	registro.erroMarcar = errors.New("redis caiu depois do envio")

	err := idempotente(telegram, registro).Notificar(context.Background(), promocaoValida())

	if err != nil {
		t.Errorf("a mensagem já saiu; devolver erro faria ela ser reenviada: %v", err)
	}
}
