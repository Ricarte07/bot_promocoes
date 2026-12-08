package queue

import (
	"context"
	"crypto/tls"
	"errors"
	"net"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

// Mesmos valores do scraper (services/scraper/infrastructure/persistencia/postgres.py).
const (
	tempoParaConectar = 10 * time.Second
	opcoesDaSessao    = "-c statement_timeout=15000 -c lock_timeout=10000"
)

// Sem keepalive, uma conexão que o servidor derruba em silêncio (o pooler do
// Supabase, a rede) continua "aberta" para o cliente, e o processo espera para
// sempre: o bot já ficou 10 horas parado assim. Com estes valores, iguais ao
// KEEPALIVE do scraper, a conexão morta cai com erro em cerca de 1 minuto.
var keepalive = net.KeepAliveConfig{Enable: true, Idle: 30 * time.Second, Interval: 10 * time.Second, Count: 3}

// ConectarPostgres abre o pool do notifier e confere que o banco responde.
// Os erros nunca trazem a URL: num servidor ela tem a senha.
func ConectarPostgres(ctx context.Context, url string) (*pgxpool.Pool, error) {
	cfg, err := configurarPostgres(url)
	if err != nil {
		return nil, err
	}
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		return nil, err
	}
	if err := pool.Ping(ctx); err != nil {
		pool.Close()
		return nil, err
	}
	return pool, nil
}

// configurarPostgres lê a URL e aplica as regras de conexão, sem tocar na rede.
func configurarPostgres(url string) (*pgxpool.Config, error) {
	cfg, err := pgxpool.ParseConfig(url)
	if err != nil {
		// Não repassa o erro: o de URL mal formada (net/url) repete a URL com a senha.
		return nil, errors.New("URL do banco do notifier inválida ou certificado ilegível (confira NOTIFIER_DATABASE_URL e sslrootcert)")
	}
	if err := exigirCertificadoVerificado(cfg); err != nil {
		return nil, err
	}

	conexao := cfg.ConnConfig
	conexao.ConnectTimeout = tempoParaConectar
	conexao.RuntimeParams["options"] = opcoesDaSessao
	// Atrás do pooler do Supabase não pode haver cache de prepared statements
	// (no scraper, prepare_threshold=None): este modo não guarda nenhum.
	conexao.DefaultQueryExecMode = pgx.QueryExecModeExec
	discador := &net.Dialer{Timeout: tempoParaConectar, KeepAliveConfig: keepalive}
	conexao.DialFunc = discador.DialContext

	cfg.MaxConns = 2 // um consumidor faz uma consulta por vez; a segunda fica de folga
	return cfg, nil
}

// exigirCertificadoVerificado recusa banco remoto sem sslmode=verify-full e
// sslrootcert, como o scraper. Banco nesta máquina pode ficar sem SSL.
// O pgx guarda o sslmode já traduzido em tls.Config: verify-full com
// certificado é o único modo que verifica a cadeia e tem RootCAs definido.
func exigirCertificadoVerificado(cfg *pgxpool.Config) error {
	conexao := cfg.ConnConfig
	// O pgx tenta cada host (e, em sslmode=prefer, cada modo) nesta ordem.
	if !destinoSeguro(conexao.Host, conexao.TLSConfig) {
		return erroSemVerificacao
	}
	for _, alternativa := range conexao.Fallbacks {
		if !destinoSeguro(alternativa.Host, alternativa.TLSConfig) {
			return erroSemVerificacao
		}
	}
	return nil
}

var erroSemVerificacao = errors.New("conexão PostgreSQL remota exige sslmode=verify-full&sslrootcert=/caminho/certificado.crt")

func destinoSeguro(host string, cfgTLS *tls.Config) bool {
	return hostLocal(host) || (cfgTLS != nil && !cfgTLS.InsecureSkipVerify && cfgTLS.RootCAs != nil)
}

func hostLocal(host string) bool {
	return strings.HasPrefix(host, "/") || host == "localhost" || host == "127.0.0.1" || host == "::1"
}
