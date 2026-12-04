// Configuração do painel: na Vercel só o usuário só-leitura e só o banco; a URL do banco
// não aceita parâmetros que mudem o destino ou desliguem a verificação do certificado.
// Rodar em web com Node 24: node --experimental-strip-types --test tests/configuracao.test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { registerHooks } from 'node:module';

registerHooks({
  resolve(specifier, context, nextResolve) {
    // Só o código do projeto usa imports sem extensão para arquivos .ts; os pacotes em node_modules ficam como estão.
    if (specifier.startsWith('.') && !/\.[a-z]+$/i.test(specifier) && !context.parentURL?.includes('/node_modules/')) return nextResolve(`${specifier}.ts`, context);
    return nextResolve(specifier, context);
  },
});
const { catalogSource, panelDatabaseUrl } = await import('../lib/catalog/settings.ts');
const { connectionConfig } = await import('../lib/catalog/postgres-source.ts');

const PAINEL = 'postgresql://painel_leitura.x:senha-painel@aws-1-sa-east-1.pooler.supabase.com:5432/postgres?sslmode=verify-full';
const PRINCIPAL = 'postgresql://postgres.x:senha-principal@aws-1-sa-east-1.pooler.supabase.com:5432/postgres?sslmode=verify-full';

// A falha carrega a etapa e um código, nunca a URL.
const falhaCom = (codigo) => (erro) => {
  assert.equal(erro.stage, 'configurar');
  assert.equal(erro.code, codigo);
  assert.ok(!erro.message.includes('senha'));
  return true;
};

test('na Vercel, sem PANEL_DATABASE_URL o painel falha em vez de usar a senha principal', () => {
  assert.throws(() => panelDatabaseUrl({ VERCEL: '1', DATABASE_URL: PRINCIPAL }), falhaCom('SEM_PANEL_DATABASE_URL'));
  assert.equal(panelDatabaseUrl({ VERCEL: '1', DATABASE_URL: PRINCIPAL, PANEL_DATABASE_URL: PAINEL }), PAINEL);
});

test('no computador de quem desenvolve, a senha principal continua valendo como reserva', () => {
  assert.equal(panelDatabaseUrl({ DATABASE_URL: PRINCIPAL }), PRINCIPAL);
  assert.equal(panelDatabaseUrl({ DATABASE_URL: PRINCIPAL, PANEL_DATABASE_URL: PAINEL }), PAINEL);
  assert.throws(() => panelDatabaseUrl({}), falhaCom('SEM_URL'));
});

test('na Vercel, a fonte precisa ser CATALOG_SOURCE=postgres, sem adivinhar', () => {
  assert.equal(catalogSource({ VERCEL: '1', CATALOG_SOURCE: 'postgres' }), 'postgres');
  // Sem a variável, não cai no arquivo JSON (que mostraria a lista sem preços como se estivesse certa).
  assert.throws(() => catalogSource({ VERCEL: '1', PANEL_DATABASE_URL: PAINEL }), falhaCom('SEM_CATALOG_SOURCE'));
  assert.throws(() => catalogSource({ VERCEL: '1', CATALOG_SOURCE: 'json' }), falhaCom('CATALOG_SOURCE'));
});

test('fora da Vercel, a fonte continua sendo escolhida pela presença do banco', () => {
  assert.equal(catalogSource({ DATABASE_URL: PRINCIPAL }), 'postgres');
  assert.equal(catalogSource({}), 'json');
  assert.equal(catalogSource({ CATALOG_SOURCE: 'json', DATABASE_URL: PRINCIPAL }), 'json');
  assert.throws(() => catalogSource({ CATALOG_SOURCE: 'mysql' }), falhaCom('CATALOG_SOURCE'));
});

test('URL do banco: parâmetro que muda o destino ou o SSL é recusado', () => {
  for (const extra of ['host=outro.exemplo.com', 'ssl=false', 'sslmode=verify-full&hostaddr=10.0.0.1', 'options=-c%20x=y']) {
    assert.throws(() => connectionConfig(`${PAINEL}&${extra}`), /parâmetro não permitido/, extra);
  }
  assert.throws(() => connectionConfig('postgresql:///postgres?sslmode=verify-full'), /host/);
});

test('URL do banco: remoto confere o certificado com a DATABASE_CA; local fica sem SSL', () => {
  const original = process.env.DATABASE_CA;
  process.env.DATABASE_CA = '-----BEGIN CERTIFICATE-----\nteste\n-----END CERTIFICATE-----\n';
  try {
    const remoto = connectionConfig(PAINEL);
    assert.deepEqual(remoto.ssl, { ca: process.env.DATABASE_CA, rejectUnauthorized: true });
    // Sem sslmode na URL o pg não consegue passar por cima da opção acima.
    assert.ok(!remoto.connectionString.includes('sslmode'));
    assert.throws(() => connectionConfig(PAINEL.replace('verify-full', 'disable')), /SSL/);
    assert.equal(connectionConfig('postgresql://u:s@localhost:5432/x').ssl, false);
  } finally {
    if (original === undefined) delete process.env.DATABASE_CA;
    else process.env.DATABASE_CA = original;
  }
});
