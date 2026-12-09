package queue

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/url"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/Ricarte07/bot_promocoes/notifier/internal/domain"
)

// Integração real, opt-in, como os testes do scraper: SKIP LOCKED não existe em fake.
// TEST_DATABASE_URL aponta a um banco *_test; cada teste cria e apaga um banco próprio.

// montarBanco cria um banco descartável com sql/schema.sql e devolve a URL dele.
func montarBanco(t *testing.T) string {
	t.Helper()
	base := os.Getenv("TEST_DATABASE_URL")
	if base == "" {
		t.Skip("defina TEST_DATABASE_URL para testar o consumidor com PostgreSQL real")
	}
	u, err := url.Parse(base)
	if err != nil || !strings.HasSuffix(u.Path, "_test") {
		t.Fatal("TEST_DATABASE_URL deve ser uma URL postgresql:// de banco com sufixo _test")
	}

	ctx := context.Background()
	admin, err := pgx.Connect(ctx, base)
	if err != nil {
		t.Fatalf("não conectei ao banco de testes: %v", err)
	}
	t.Cleanup(func() { admin.Close(ctx) })

	sufixo := make([]byte, 8)
	_, _ = rand.Read(sufixo)
	nome := "notifier_" + hex.EncodeToString(sufixo) + "_test"
	if _, err := admin.Exec(ctx, "CREATE DATABASE "+nome); err != nil {
		t.Fatalf("criar banco: %v", err)
	}
	// Somente o banco de nome aleatório criado acima é removido.
	t.Cleanup(func() { _, _ = admin.Exec(ctx, "DROP DATABASE "+nome+" WITH (FORCE)") })

	u.Path = "/" + nome
	conexao, err := pgx.Connect(ctx, u.String())
	if err != nil {
		t.Fatalf("conectar ao banco novo: %v", err)
	}
	defer conexao.Close(ctx)
	if err := conexao.PgConn().Exec(ctx, lerSchema(t)).Close(); err != nil {
		t.Fatalf("aplicar sql/schema.sql: %v", err)
	}
	return u.String()
}

func lerSchema(t *testing.T) string {
	t.Helper()
	_, arquivo, _, _ := runtime.Caller(0)
	raiz := filepath.Join(filepath.Dir(arquivo), "..", "..", "..", "..", "..")
	conteudo, err := os.ReadFile(filepath.Join(raiz, "sql", "schema.sql"))
	if err != nil {
		t.Fatal(err)
	}
	return string(conteudo)
}

func conectarTeste(t *testing.T, url string) *pgxpool.Pool {
	t.Helper()
	pool, err := ConectarPostgres(context.Background(), url)
	if err != nil {
		t.Fatalf("ConectarPostgres: %v", err)
	}
	t.Cleanup(pool.Close)
	return pool
}

func eventoDoProduto(produtoID string) string {
	return strings.Replace(eventoExemplo, `"produto_id": "725571"`, `"produto_id": "`+produtoID+`"`, 1)
}

// consultavel aceita tanto o pool quanto uma conexão avulsa.
type consultavel interface {
	QueryRow(ctx context.Context, sql string, args ...any) pgx.Row
}

func inserirEvento(t *testing.T, pool consultavel, payload string) int64 {
	t.Helper()
	var id int64
	err := pool.QueryRow(context.Background(),
		"INSERT INTO public.eventos_pendentes (payload) VALUES ($1::jsonb) RETURNING id", payload).Scan(&id)
	if err != nil {
		t.Fatalf("inserir evento: %v", err)
	}
	return id
}

func consultar[T any](t *testing.T, pool consultavel, sql string, args ...any) T {
	t.Helper()
	var valor T
	if err := pool.QueryRow(context.Background(), sql, args...).Scan(&valor); err != nil {
		t.Fatalf("%s: %v", sql, err)
	}
	return valor
}

// executarAte roda o consumidor até a condição valer (ou 10 s) e o encerra pelo contexto.
func executarAte(t *testing.T, consumidor *ConsumidorPostgres, tratar func(domain.Promocao) error, condicao func() bool) {
	t.Helper()
	ctx, cancelar := context.WithCancel(context.Background())
	terminou := make(chan error, 1)
	go func() {
		terminou <- consumidor.Executar(ctx, func(_ context.Context, p domain.Promocao) error { return tratar(p) })
	}()

	limite := time.Now().Add(10 * time.Second)
	for !condicao() && time.Now().Before(limite) {
		time.Sleep(20 * time.Millisecond)
	}
	cancelar()
	if err := <-terminou; !errors.Is(err, context.Canceled) {
		t.Fatalf("esperava terminar pelo contexto, veio %v", err)
	}
	if !condicao() {
		t.Fatal("a condição esperada não aconteceu em 10 s")
	}
}

func novoConsumidorDeTeste(pool *pgxpool.Pool, log *slog.Logger) *ConsumidorPostgres {
	if log == nil {
		log = slog.New(slog.NewTextHandler(io.Discard, nil))
	}
	return NovoConsumidorPostgres(pool, log, ComEsperaSemPendentes(20*time.Millisecond))
}

// registroDeLog guarda o log em memória; o mutex permite ler enquanto o consumidor escreve.
type registroDeLog struct {
	mu    sync.Mutex
	texto bytes.Buffer
}

func (r *registroDeLog) Write(p []byte) (int, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.texto.Write(p)
}

func (r *registroDeLog) String() string {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.texto.String()
}

func TestDoisConsumidoresEnviamCadaEventoUmaVez(t *testing.T) {
	url := montarBanco(t)
	pool := conectarTeste(t, url)
	const total = 40
	for i := range total {
		inserirEvento(t, pool, eventoDoProduto(fmt.Sprintf("p%02d", i)))
	}

	var mu sync.Mutex
	envios := map[string]int{}
	tratar := func(p domain.Promocao) error {
		mu.Lock()
		envios[p.ProdutoID]++
		mu.Unlock()
		time.Sleep(2 * time.Millisecond) // dá tempo de o outro consumidor reservar no meio
		return nil
	}
	todosEnviados := func() bool {
		return consultar[int](t, pool, "SELECT count(*) FROM public.eventos_pendentes WHERE enviado_em IS NOT NULL") == total
	}

	// Dois consumidores, cada um com o próprio pool, como dois processos do notifier.
	ctx, cancelar := context.WithCancel(context.Background())
	terminou := make(chan error, 2)
	for range 2 {
		consumidor := novoConsumidorDeTeste(conectarTeste(t, url), nil)
		go func() {
			terminou <- consumidor.Executar(ctx, func(_ context.Context, p domain.Promocao) error { return tratar(p) })
		}()
	}
	limite := time.Now().Add(10 * time.Second)
	for !todosEnviados() && time.Now().Before(limite) {
		time.Sleep(20 * time.Millisecond)
	}
	cancelar()
	for range 2 {
		if err := <-terminou; !errors.Is(err, context.Canceled) {
			t.Fatalf("esperava terminar pelo contexto, veio %v", err)
		}
	}

	if len(envios) != total {
		t.Fatalf("esperava %d produtos enviados, vieram %d", total, len(envios))
	}
	for produto, n := range envios {
		if n != 1 {
			t.Errorf("produto %s enviado %d vezes", produto, n)
		}
	}
}

func TestReservaVencidaEPegaPorOutroConsumidor(t *testing.T) {
	pool := conectarTeste(t, montarBanco(t))
	vencida := inserirEvento(t, pool, eventoDoProduto("vencida"))
	emAndamento := inserirEvento(t, pool, eventoDoProduto("em-andamento"))
	_, err := pool.Exec(context.Background(), `
		UPDATE public.eventos_pendentes
		   SET reserva_token = gen_random_uuid(),
		       reservado_ate = CASE WHEN id = $1 THEN now() - interval '1 second' ELSE now() + interval '1 hour' END
		 WHERE id IN ($1, $2)`, vencida, emAndamento)
	if err != nil {
		t.Fatal(err)
	}

	var recebidas []string
	executarAte(t, novoConsumidorDeTeste(pool, nil),
		func(p domain.Promocao) error { recebidas = append(recebidas, p.ProdutoID); return nil },
		func() bool {
			return consultar[bool](t, pool, "SELECT enviado_em IS NOT NULL FROM public.eventos_pendentes WHERE id = $1", vencida)
		})

	if len(recebidas) != 1 || recebidas[0] != "vencida" {
		t.Errorf("esperava só o evento de reserva vencida, veio %v", recebidas)
	}
	if consultar[bool](t, pool, "SELECT enviado_em IS NOT NULL FROM public.eventos_pendentes WHERE id = $1", emAndamento) {
		t.Error("evento com reserva ainda válida de outro consumidor não deveria ser enviado")
	}
}

func TestConclusaoComTokenErradoNaoMarcaComoEnviado(t *testing.T) {
	pool := conectarTeste(t, montarBanco(t))
	id := inserirEvento(t, pool, eventoExemplo)
	consumidor := novoConsumidorDeTeste(pool, nil)
	ctx := context.Background()

	reservados, err := consumidor.reservar(ctx)
	if err != nil || len(reservados) != 1 {
		t.Fatalf("esperava reservar 1 evento, veio %d (erro %v)", len(reservados), err)
	}
	outro := reservados[0]
	outro.token = "00000000-0000-0000-0000-000000000000"

	consumidor.concluir(ctx, outro)
	if consultar[bool](t, pool, "SELECT enviado_em IS NOT NULL FROM public.eventos_pendentes WHERE id = $1", id) {
		t.Fatal("conclusão com token de outra reserva não deveria marcar como enviado")
	}

	consumidor.concluir(ctx, reservados[0])
	if !consultar[bool](t, pool, "SELECT enviado_em IS NOT NULL FROM public.eventos_pendentes WHERE id = $1", id) {
		t.Error("conclusão com o token da reserva deveria marcar como enviado")
	}
}

func TestFalhaNoEnvioAdiaOEventoEGuardaOErro(t *testing.T) {
	pool := conectarTeste(t, montarBanco(t))
	id := inserirEvento(t, pool, eventoExemplo)

	executarAte(t, novoConsumidorDeTeste(pool, nil),
		func(domain.Promocao) error { return errors.New("telegram fora do ar") },
		func() bool {
			return consultar[int](t, pool, "SELECT tentativas FROM public.eventos_pendentes WHERE id = $1", id) >= 1
		})

	var (
		tentativas      int
		ultimoErro      string
		enviado, adiado bool
		reservaLiberada bool
	)
	err := pool.QueryRow(context.Background(), `
		SELECT tentativas, ultimo_erro, enviado_em IS NOT NULL,
		       disponivel_em > now() + interval '50 seconds',
		       reservado_ate IS NULL AND reserva_token IS NULL
		  FROM public.eventos_pendentes WHERE id = $1`, id).
		Scan(&tentativas, &ultimoErro, &enviado, &adiado, &reservaLiberada)
	if err != nil {
		t.Fatal(err)
	}
	if tentativas != 1 {
		t.Errorf("tentativas = %d, esperava 1 (o evento adiado não volta antes da revisão)", tentativas)
	}
	if !strings.Contains(ultimoErro, "telegram fora do ar") {
		t.Errorf("ultimo_erro = %q", ultimoErro)
	}
	if enviado {
		t.Error("evento que falhou não pode ficar como enviado")
	}
	if !adiado {
		t.Error("disponivel_em deveria avançar cerca de RevisaoPadrao")
	}
	if !reservaLiberada {
		t.Error("a reserva deveria ser liberada para a revisão não esperar o fim dela")
	}
}

func TestErroPermanenteEDescartadoQuandoAsTentativasAcabam(t *testing.T) {
	pool := conectarTeste(t, montarBanco(t))
	id := inserirEvento(t, pool, eventoExemplo)
	registro := &registroDeLog{}
	consumidor := novoConsumidorDeTeste(pool, slog.New(slog.NewTextHandler(registro, nil)))
	consumidor.revisao = 0 // sem espera: as 3 tentativas saem em seguida
	consumidor.maxTentativas = 3

	chamadas := 0
	var mu sync.Mutex
	executarAte(t, consumidor,
		func(domain.Promocao) error {
			mu.Lock()
			defer mu.Unlock()
			chamadas++
			return errors.New("Bad Request: chat not found")
		},
		func() bool {
			return consultar[bool](t, pool, "SELECT enviado_em IS NOT NULL FROM public.eventos_pendentes WHERE id = $1", id)
		})

	var tentativas int
	var ultimoErro string
	if err := pool.QueryRow(context.Background(),
		"SELECT tentativas, ultimo_erro FROM public.eventos_pendentes WHERE id = $1", id).
		Scan(&tentativas, &ultimoErro); err != nil {
		t.Fatal(err)
	}
	mu.Lock()
	defer mu.Unlock()
	if tentativas != 3 || chamadas != 3 {
		t.Errorf("tentativas = %d, envios = %d; esperava 3 de cada", tentativas, chamadas)
	}
	if !strings.HasPrefix(ultimoErro, "descartado após 3 tentativas: ") || !strings.Contains(ultimoErro, "chat not found") {
		t.Errorf("ultimo_erro = %q", ultimoErro)
	}
	if !strings.Contains(registro.String(), "tentativas esgotadas") {
		t.Errorf("o descarte deveria aparecer no log: %s", registro.String())
	}
}

func TestPayloadForaDoContratoNaoVoltaEAvisaNoLog(t *testing.T) {
	pool := conectarTeste(t, montarBanco(t))
	invalido := inserirEvento(t, pool, `{"tipo": "outro_evento"}`)
	valido := inserirEvento(t, pool, eventoExemplo)
	log := &registroDeLog{}
	consumidor := novoConsumidorDeTeste(pool, slog.New(slog.NewTextHandler(log, nil)))

	var recebidas int
	executarAte(t, consumidor,
		func(domain.Promocao) error { recebidas++; return nil },
		func() bool {
			return consultar[int](t, pool, "SELECT count(*) FROM public.eventos_pendentes WHERE enviado_em IS NOT NULL") == 2
		})

	if recebidas != 1 {
		t.Errorf("só o evento válido deveria chegar ao tratador, chegaram %d", recebidas)
	}
	if erro := consultar[*string](t, pool, "SELECT ultimo_erro FROM public.eventos_pendentes WHERE id = $1", invalido); erro == nil || *erro == "" {
		t.Error("o evento fora do contrato deveria guardar o motivo em ultimo_erro")
	}
	if erro := consultar[*string](t, pool, "SELECT ultimo_erro FROM public.eventos_pendentes WHERE id = $1", valido); erro != nil {
		t.Errorf("o evento válido não deveria ter erro, veio %q", *erro)
	}
	if reservados, err := consumidor.reservar(context.Background()); err != nil || len(reservados) != 0 {
		t.Errorf("o evento descartado não deveria ser reservado de novo: %d (erro %v)", len(reservados), err)
	}
	if !strings.Contains(log.String(), "level=WARN") {
		t.Errorf("esperava um aviso no log, veio:\n%s", log.String())
	}
}

func TestEventoParaOFuturoNaoEEnviado(t *testing.T) {
	pool := conectarTeste(t, montarBanco(t))
	id := inserirEvento(t, pool, eventoExemplo)
	if _, err := pool.Exec(context.Background(),
		"UPDATE public.eventos_pendentes SET disponivel_em = now() + interval '1 hour' WHERE id = $1", id); err != nil {
		t.Fatal(err)
	}

	reservados, err := novoConsumidorDeTeste(pool, nil).reservar(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if len(reservados) != 0 {
		t.Errorf("evento com disponivel_em no futuro não deveria ser reservado, veio %d", len(reservados))
	}
}

func TestCancelarContextoEncerraOConsumidor(t *testing.T) {
	pool := conectarTeste(t, montarBanco(t))
	// Espera padrão (5 s): o cancelamento tem de interromper a pausa, não esperar ela acabar.
	consumidor := NovoConsumidorPostgres(pool, slog.New(slog.NewTextHandler(io.Discard, nil)))

	ctx, cancelar := context.WithCancel(context.Background())
	terminou := make(chan error, 1)
	go func() {
		terminou <- consumidor.Executar(ctx, func(context.Context, domain.Promocao) error { return nil })
	}()
	time.Sleep(200 * time.Millisecond)
	cancelar()

	select {
	case err := <-terminou:
		if !errors.Is(err, context.Canceled) {
			t.Errorf("esperava context.Canceled, veio %v", err)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("o consumidor não encerrou depois do cancelamento")
	}
}

func TestQuedaDaConexaoNaoDerrubaOConsumidor(t *testing.T) {
	url := montarBanco(t)
	pool := conectarTeste(t, url)
	consumidor := novoConsumidorDeTeste(pool, nil)
	// Conexão avulsa, fora do pool do consumidor: é ela que derruba as outras.
	admin, err := pgx.Connect(context.Background(), url)
	if err != nil {
		t.Fatal(err)
	}
	defer admin.Close(context.Background())

	var recebidas int
	primeiraLeitura := false
	executarAte(t, consumidor,
		func(domain.Promocao) error { recebidas++; return nil },
		func() bool {
			if !primeiraLeitura {
				// Derruba as conexões do consumidor no servidor, como o pooler faz, e só então põe o evento.
				primeiraLeitura = true
				time.Sleep(100 * time.Millisecond)
				derrubadas := consultar[int](t, admin, `
					SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity
					 WHERE datname = current_database() AND pid <> pg_backend_pid()`)
				if derrubadas == 0 {
					t.Error("nenhuma conexão do consumidor foi derrubada; o teste não provou nada")
				}
				inserirEvento(t, admin, eventoExemplo)
			}
			return consultar[int](t, admin, "SELECT count(*) FROM public.eventos_pendentes WHERE enviado_em IS NOT NULL") == 1
		})

	if recebidas != 1 {
		t.Errorf("depois da queda o evento deveria chegar uma vez, chegou %d", recebidas)
	}
}

func TestLinhaTravadaPorOutroConsumidorEPuladaSemEsperar(t *testing.T) {
	url := montarBanco(t)
	pool := conectarTeste(t, url)
	travado := inserirEvento(t, pool, eventoDoProduto("travado"))
	livre := inserirEvento(t, pool, eventoDoProduto("livre"))

	// Outro consumidor no meio da reserva: a linha fica travada até o fim da transação dele.
	outro, err := pgx.Connect(context.Background(), url)
	if err != nil {
		t.Fatal(err)
	}
	defer outro.Close(context.Background())
	transacao, err := outro.Begin(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	defer transacao.Rollback(context.Background())
	if _, err := transacao.Exec(context.Background(),
		"SELECT 1 FROM public.eventos_pendentes WHERE id = $1 FOR UPDATE", travado); err != nil {
		t.Fatal(err)
	}

	ctx, cancelar := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancelar()
	reservados, err := novoConsumidorDeTeste(pool, nil).reservar(ctx)
	if err != nil {
		t.Fatalf("a reserva deveria pular a linha travada em vez de esperar: %v", err)
	}
	if len(reservados) != 1 || reservados[0].id != livre {
		t.Errorf("esperava reservar só o evento livre (%d), veio %+v", livre, reservados)
	}
}
