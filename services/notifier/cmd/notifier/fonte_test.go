package main

import (
	"context"
	"io"
	"log/slog"
	"strings"
	"testing"

	"github.com/Ricarte07/bot_promocoes/notifier/internal/infrastructure/queue"
)

func TestFontePadraoERedis(t *testing.T) {
	t.Setenv("NOTIFIER_FONTE", "")
	t.Setenv("NOTIFIER_DATABASE_URL", "")

	fonte, url, err := lerFonte()
	if err != nil {
		t.Fatalf("erro inesperado: %v", err)
	}
	if fonte != fonteRedis || url != "" {
		t.Errorf("fonte = %q, url = %q; esperava redis sem URL do banco", fonte, url)
	}
}

func TestFontePostgresExigeAURLDoBancoDoNotifier(t *testing.T) {
	t.Setenv("NOTIFIER_FONTE", "postgres")
	t.Setenv("NOTIFIER_DATABASE_URL", "")
	t.Setenv("DATABASE_URL", "postgresql://scraper_bot:senha@localhost/promo") // a do scraper não serve

	if _, _, err := lerFonte(); err == nil || !strings.Contains(err.Error(), "NOTIFIER_DATABASE_URL") {
		t.Errorf("esperava pedir NOTIFIER_DATABASE_URL, veio %v", err)
	}

	t.Setenv("NOTIFIER_DATABASE_URL", "postgresql://notifier:senha@localhost/promo")
	fonte, url, err := lerFonte()
	if err != nil {
		t.Fatalf("erro inesperado: %v", err)
	}
	if fonte != fontePostgres || url != "postgresql://notifier:senha@localhost/promo" {
		t.Errorf("fonte = %q, url = %q", fonte, url)
	}
}

func TestFonteDesconhecidaERecusada(t *testing.T) {
	t.Setenv("NOTIFIER_FONTE", "kafka")
	if _, _, err := lerFonte(); err == nil {
		t.Error("esperava recusar fonte desconhecida")
	}
}

func TestFonteRedisContinuaComOConsumidorDoStream(t *testing.T) {
	log := slog.New(slog.NewTextHandler(io.Discard, nil))
	fonte, fechar, err := montarFonte(context.Background(), config{fonte: fonteRedis}, nil, log)
	if err != nil {
		t.Fatalf("erro inesperado: %v", err)
	}
	defer fechar()
	if _, ok := fonte.(*queue.Consumidor); !ok {
		t.Errorf("com a fonte redis esperava o consumidor do stream, veio %T", fonte)
	}
}

func TestFontePostgresInacessivelNaoMostraASenha(t *testing.T) {
	log := slog.New(slog.NewTextHandler(io.Discard, nil))
	url := "postgresql://notifier:senhasecreta@127.0.0.1:1/promo?sslmode=disable&connect_timeout=1"
	_, _, err := montarFonte(context.Background(), config{fonte: fontePostgres, bancoURL: url}, nil, log)
	if err == nil {
		t.Fatal("esperava falha de conexão")
	}
	if strings.Contains(err.Error(), "senhasecreta") || strings.Contains(err.Error(), url) {
		t.Errorf("o erro mostra a URL ou a senha: %v", err)
	}
}
