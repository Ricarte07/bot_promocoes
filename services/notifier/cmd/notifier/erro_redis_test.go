package main

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"
)

const senhaFalsa = "SenhaFalsa123"

func TestErroRedisSemSegredosEscondeSenhaEURL(t *testing.T) {
	url := "redis://bot:" + senhaFalsa + "@redis.exemplo.com:6379/0"
	casos := map[string]error{
		"erro que repete a URL":   errors.New("falhou ao falar com " + url),
		"erro que repete a senha": errors.New("WRONGPASS " + senhaFalsa),
	}
	for nome, err := range casos {
		mensagem := erroRedisSemSegredos(err, url)
		if strings.Contains(mensagem, senhaFalsa) || strings.Contains(mensagem, url) {
			t.Errorf("%s: a mensagem vazou a senha ou a URL: %q", nome, mensagem)
		}
	}
}

func TestConectarRedisComURLInvalidaNaoMostraASenha(t *testing.T) {
	// Porta inválida: o erro do net/url repete a URL inteira, com a senha.
	url := "redis://bot:" + senhaFalsa + "@redis.exemplo.com:porta/0"
	_, err := conectarRedis(context.Background(), url)
	if err == nil {
		t.Fatal("esperava erro com URL inválida")
	}
	if !strings.Contains(err.Error(), senhaFalsa) {
		t.Log("o erro original já não traz a senha; o teste continua valendo")
	}
	mensagem := erroRedisSemSegredos(err, url)
	if strings.Contains(mensagem, senhaFalsa) {
		t.Errorf("a mensagem do log vazou a senha: %q", mensagem)
	}
}

func TestConectarRedisForaDoArNaoMostraASenha(t *testing.T) {
	// Porta 1 do próprio computador: ninguém atende, a conexão falha logo.
	url := "redis://bot:" + senhaFalsa + "@127.0.0.1:1/0"
	ctx, cancelar := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancelar()
	_, err := conectarRedis(ctx, url)
	if err == nil {
		t.Fatal("esperava erro sem Redis na porta 1")
	}
	if mensagem := erroRedisSemSegredos(err, url); strings.Contains(mensagem, senhaFalsa) {
		t.Errorf("a mensagem do log vazou a senha: %q", mensagem)
	}
}
