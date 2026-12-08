package queue

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/pem"
	"math/big"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

// certificadoDeTeste grava um certificado de CA qualquer, só para o pgx ter o que ler em sslrootcert.
func certificadoDeTeste(t *testing.T) string {
	t.Helper()
	chave, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	modelo := &x509.Certificate{
		SerialNumber:          big.NewInt(1),
		Subject:               pkix.Name{CommonName: "CA de teste"},
		NotBefore:             time.Now().Add(-time.Hour),
		NotAfter:              time.Now().Add(time.Hour),
		IsCA:                  true,
		BasicConstraintsValid: true,
		KeyUsage:              x509.KeyUsageCertSign,
	}
	der, err := x509.CreateCertificate(rand.Reader, modelo, modelo, &chave.PublicKey, chave)
	if err != nil {
		t.Fatal(err)
	}
	caminho := filepath.Join(t.TempDir(), "ca.crt")
	if err := os.WriteFile(caminho, pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}), 0o600); err != nil {
		t.Fatal(err)
	}
	return caminho
}

func TestBancoRemotoExigeVerifyFullComCertificado(t *testing.T) {
	ca := certificadoDeTeste(t)
	remoto := "postgresql://notifier:senhasecreta@banco.exemplo.com:5432/postgres"
	recusadas := map[string]string{
		"sem sslmode":                   remoto,
		"sslmode=disable":               remoto + "?sslmode=disable",
		"sslmode=require":               remoto + "?sslmode=require",
		"sslmode=verify-ca":             remoto + "?sslmode=verify-ca&sslrootcert=" + ca,
		"verify-full sem o certificado": remoto + "?sslmode=verify-full",
		"um dos hosts sem verificação":  "postgresql://notifier:senhasecreta@localhost,banco.exemplo.com/postgres?sslmode=disable",
	}
	for nome, url := range recusadas {
		if _, err := configurarPostgres(url); err == nil {
			t.Errorf("%s: esperava recusar a conexão remota", nome)
		} else if strings.Contains(err.Error(), "senhasecreta") {
			t.Errorf("%s: o erro mostra a senha: %v", nome, err)
		}
	}

	if _, err := configurarPostgres(remoto + "?sslmode=verify-full&sslrootcert=" + ca); err != nil {
		t.Errorf("verify-full com certificado deveria ser aceito: %v", err)
	}
}

func TestBancoLocalPodeFicarSemSSL(t *testing.T) {
	for _, url := range []string{
		"postgresql://promo:senha@localhost:5432/promo?sslmode=disable",
		"postgresql://promo:senha@127.0.0.1:5432/promo?sslmode=disable",
	} {
		if _, err := configurarPostgres(url); err != nil {
			t.Errorf("%s: banco local sem SSL deveria ser aceito: %v", url, err)
		}
	}
}

func TestConexaoNaoPreparaStatementsETemTimeoutsEKeepalive(t *testing.T) {
	cfg, err := configurarPostgres("postgresql://promo:senha@127.0.0.1:5432/promo?sslmode=disable")
	if err != nil {
		t.Fatal(err)
	}
	if cfg.ConnConfig.DefaultQueryExecMode != pgx.QueryExecModeExec {
		t.Errorf("modo de execução = %v, esperava QueryExecModeExec (sem cache de prepared statements)", cfg.ConnConfig.DefaultQueryExecMode)
	}
	if cfg.ConnConfig.ConnectTimeout <= 0 {
		t.Error("sem timeout de conexão")
	}
	if opcoes := cfg.ConnConfig.RuntimeParams["options"]; !strings.Contains(opcoes, "statement_timeout") {
		t.Errorf("sem statement_timeout nas opções da sessão: %q", opcoes)
	}
	if cfg.ConnConfig.DialFunc == nil {
		t.Error("sem a conexão TCP com keepalive próprio")
	}
}

func TestURLInvalidaNaoMostraASenha(t *testing.T) {
	_, err := configurarPostgres("postgresql://notifier:senhasecreta@banco:porta/postgres")
	if err == nil {
		t.Fatal("esperava erro para URL inválida")
	}
	if strings.Contains(err.Error(), "senhasecreta") {
		t.Errorf("o erro mostra a senha: %v", err)
	}
}
