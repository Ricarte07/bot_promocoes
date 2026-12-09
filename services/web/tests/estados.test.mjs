// O painel diz a verdade: falha, banco vazio e dados viram telas diferentes, e cada
// leitura deixa no log a etapa em que parou, sem endereço nem senha.
// Rodar em web com Node 24: node --experimental-strip-types --test tests/estados.test.mjs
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
const { readPostgresProducts, readProductHistory } = await import('../lib/catalog/postgres-source.ts');
const { ReadFailure } = await import('../lib/catalog/read-failure.ts');
const { getCatalog, getProductHistory, latestCollection } = await import('../lib/catalog.ts');
const { catalogView, formatMoment, timeLine } = await import('../lib/catalog/view.ts');

const OFERTA = {
  loja: 'kabum', produto_id: '1', nome: 'Placa', url: 'https://www.kabum.com.br/produto/1/x',
  preco_atual: '90', preco_referencia: '100', preco_final: '90', em_promocao: true,
  atualizada_em: '2026-12-03T15:58:00.000000Z',
};

// Cliente falso do pg: responde pelas tabelas da consulta e anota o que recebeu.
function clienteFalso({ ofertas = [], historico = [], falharEm = null, erro = { code: 'ETIMEDOUT' } } = {}) {
  const chamadas = [];
  const cliente = {
    chamadas,
    encerrado: false,
    async connect() {
      chamadas.push('connect');
      if (falharEm === 'connect') throw Object.assign(new Error('host secreto.supabase.com'), erro);
    },
    parametros: [],
    async query(sql, params) {
      const nome = sql.includes('historico_precos') ? 'historico' : sql.includes('public.ofertas') ? 'ofertas' : sql.trim().split(' ')[0];
      chamadas.push(nome);
      if (params) cliente.parametros.push(params);
      if (falharEm === nome) throw Object.assign(new Error('senha secreta'), erro);
      return { rows: nome === 'ofertas' ? ofertas : nome === 'historico' ? historico : [] };
    },
    async end() {
      cliente.encerrado = true;
    },
  };
  return cliente;
}

async function comAmbiente(variaveis, fazer) {
  const original = Object.fromEntries(Object.keys(variaveis).map((k) => [k, process.env[k]]));
  Object.assign(process.env, variaveis);
  try {
    return await fazer();
  } finally {
    for (const [chave, valor] of Object.entries(original)) {
      if (valor === undefined) delete process.env[chave];
      else process.env[chave] = valor;
    }
  }
}

const URL_LOCAL = { PANEL_DATABASE_URL: 'postgresql://painel:segredo@127.0.0.1:5432/teste' };

// Uma leitura do catálogo como a página recebe.
const catalogo = (campos) => ({
  products: [], source: 'postgres', error: false, loadedAt: '2026-12-03T16:10:00.000Z',
  lastCollection: null, errorId: null, ...campos,
});

test('cenário 1: a conexão falha e a leitura para em "conectar", com o código e sem a mensagem', async () => {
  const cliente = clienteFalso({ falharEm: 'connect', erro: { code: 'ENOTFOUND' } });
  await comAmbiente(URL_LOCAL, async () => {
    await assert.rejects(readPostgresProducts(() => cliente), (erro) => {
      assert.ok(erro instanceof ReadFailure);
      assert.equal(erro.stage, 'conectar');
      assert.equal(erro.code, 'ENOTFOUND');
      assert.ok(!erro.message.includes('secreto'));
      return true;
    });
  });
});

test('cenário 2: a lista não lê o histórico; ele vem por produto, quando é aberto', async () => {
  const cliente = clienteFalso({ ofertas: [OFERTA] });
  const produtos = await comAmbiente(URL_LOCAL, () => readPostgresProducts(() => cliente));
  assert.deepEqual(cliente.chamadas, ['connect', 'ofertas']);
  // undefined: o painel sabe que ainda precisa buscar (diferente de "sem histórico").
  assert.equal(produtos[0].history, undefined);
  assert.equal(cliente.encerrado, true);
});

test('histórico de um produto: só aquele produto, fechado na última visita do bot', async () => {
  const cliente = clienteFalso({
    ofertas: [{ preco_atual: '90', atualizada_em: '2026-12-03T15:58:00.000000Z' }],
    historico: [
      { preco: '100', coletado_em: '2026-12-01T10:00:00.000000Z' },
      { preco: '90', coletado_em: '2026-12-02T10:00:00.000000Z' },
    ],
  });
  const pontos = await comAmbiente(URL_LOCAL, () => readProductHistory('kabum', '1', () => cliente));
  assert.deepEqual(pontos.map((p) => p.price), [100, 90, 90]);
  assert.equal(pontos.at(-1).date, '2026-12-03T15:58:00.000000Z');
  // A loja e o código vão como parâmetros, nunca colados no SQL.
  assert.deepEqual(cliente.parametros, [['kabum', '1'], ['kabum', '1']]);
  assert.deepEqual(cliente.chamadas, ['connect', 'BEGIN', 'ofertas', 'historico', 'COMMIT']);
});

test('histórico de produto que não está no banco: null', async () => {
  const cliente = clienteFalso();
  assert.equal(await comAmbiente(URL_LOCAL, () => readProductHistory('kabum', '404', () => cliente)), null);
});

test('histórico que falha: para em "ler_historico", fecha a conexão e não vaza a mensagem', async () => {
  const cliente = clienteFalso({ ofertas: [{ preco_atual: '90' }], falharEm: 'historico', erro: { code: '57014' } });
  await comAmbiente(URL_LOCAL, async () => {
    await assert.rejects(readProductHistory('kabum', '1', () => cliente), { stage: 'ler_historico', code: '57014' });
  });
  assert.equal(cliente.encerrado, true);
});

test('/api/historico: chave inválida nem chega ao banco; falha vira código, sem detalhe', async () => {
  let chamou = false;
  const ler = async () => { chamou = true; return []; };
  for (const [loja, id] of [[null, '1'], ['kabum', null], ['kabum', "1' OR 1=1"], ['KABUM', '1'], ['kabum', 'x'.repeat(81)]]) {
    assert.deepEqual(await getProductHistory(loja, id, ler), { status: 'invalido' });
  }
  assert.equal(chamou, false);

  const ambiente = { ...URL_LOCAL, CATALOG_SOURCE: 'postgres' };
  const ok = await comAmbiente(ambiente, () => getProductHistory('kabum', '1', async () => [{ price: 1, date: 'd' }]));
  assert.deepEqual(ok, { status: 'ok', history: [{ price: 1, date: 'd' }] });
  assert.deepEqual(await comAmbiente(ambiente, () => getProductHistory('kabum', '1', async () => null)), { status: 'nao_encontrado' });

  const erros = [];
  const original = console.error;
  console.error = (linha) => erros.push(linha);
  try {
    const falha = await comAmbiente(ambiente, () => getProductHistory('kabum', '1', async () => {
      throw new ReadFailure('ler_historico', '57014');
    }));
    assert.equal(falha.status, 'falha');
    assert.match(falha.errorId, /^[0-9a-f]{8}$/);
  } finally {
    console.error = original;
  }
  assert.match(erros[0], /"etapa":"ler_historico"/);
  assert.ok(!erros[0].includes('segredo'));
});

test('cenário 3: banco vazio vira a tela "nenhum produto ainda", sem frase de frescor', async () => {
  const cliente = clienteFalso();
  const produtos = await comAmbiente(URL_LOCAL, () => readPostgresProducts(() => cliente));
  assert.deepEqual(produtos, []);
  assert.deepEqual(cliente.chamadas, ['connect', 'ofertas']);
  const vista = catalogView(catalogo({ products: produtos }), null);
  assert.equal(vista.kind, 'vazio');
  assert.equal(timeLine(vista), 'Consultado às 13:10');
});

test('cenário 4: com produtos, mostra a hora da consulta e a da última coleta, separadas', async () => {
  const cliente = clienteFalso({
    ofertas: [OFERTA, { ...OFERTA, produto_id: '2', atualizada_em: '2026-12-03T15:40:00.000000Z' }],
  });
  const produtos = await comAmbiente(URL_LOCAL, () => readPostgresProducts(() => cliente));
  assert.equal(produtos.length, 2);
  const lido = catalogo({ products: produtos, lastCollection: latestCollection(produtos) });
  const vista = catalogView(lido, null);
  assert.equal(vista.kind, 'dados');
  // 16:10 e 15:58 em UTC são 13:10 e 12:58 em Brasília.
  assert.equal(timeLine(vista), 'Consultado às 13:10 · Última coleta do bot: 12:58');
});

test('falha sem dados anteriores: nenhum produto, número ou horário vai para a tela', () => {
  const vista = catalogView(catalogo({ error: true, errorId: 'ab12cd34' }), null);
  assert.deepEqual(vista, { kind: 'falha', errorId: 'ab12cd34' });
  assert.equal(timeLine(vista), null);
  // Uma leitura anterior vazia não conta como dado para mostrar.
  assert.equal(catalogView(catalogo({ error: true }), catalogo()).kind, 'falha');
});

test('atualização que falha mantém os dados anteriores e avisa', () => {
  const anterior = catalogo({ products: [{ id: '1' }], lastCollection: '2026-12-03T15:58:00.000Z' });
  const falha = catalogo({ error: true, loadedAt: '2026-12-03T16:15:00.000Z', errorId: 'ab12cd34' });
  const vista = catalogView(falha, anterior);
  assert.equal(vista.kind, 'dados');
  assert.equal(vista.catalog, anterior);
  assert.equal(
    timeLine(vista),
    'Mostrando dados de 13:10; a atualização das 13:15 falhou · Última coleta do bot: 12:58',
  );
});

test('coleta de outro dia leva a data: só a hora esconderia um bot parado há dias', () => {
  assert.equal(formatMoment('2026-11-30T15:58:00Z', '2026-12-03T16:10:00Z'), '30/11 às 12:58');
  assert.equal(formatMoment('2026-12-03T15:58:00Z', '2026-12-03T16:10:00Z'), '12:58');
  assert.equal(latestCollection([{ updated: null }, { updated: '2026-12-01T10:00:00Z' }, { updated: '2026-11-30T10:00:00Z' }]),
    '2026-12-01T10:00:00Z');
  assert.equal(latestCollection([{ updated: null }]), null);
});

test('getCatalog que falha registra etapa, código e id no log, sem a URL nem a senha', async () => {
  const linhas = [];
  const { error, info } = console;
  console.error = (linha) => linhas.push(linha);
  console.info = (linha) => linhas.push(linha);
  try {
    const resultado = await comAmbiente(
      {
        CATALOG_SOURCE: 'postgres',
        // Vazio (e não apagado): senão o painel leria o usuário só-leitura do .env da raiz.
        PANEL_DATABASE_URL: '',
        DATABASE_URL: 'postgresql://usuario:segredo@endereco-inexistente.invalid/teste',
      },
      getCatalog,
    );
    assert.equal(resultado.error, true);
    assert.deepEqual(resultado.products, []);
    assert.equal(resultado.lastCollection, null);
    assert.match(resultado.errorId, /^[0-9a-f]{8}$/);
    // Só as linhas do catálogo: rodando sozinho, o Node também avisa pelo console.error.
    const doCatalogo = linhas.filter((linha) => String(linha).startsWith('{"evento":"catalogo"'));
    assert.equal(doCatalogo.length, 1);
    const registro = JSON.parse(doCatalogo[0]);
    assert.equal(registro.evento, 'catalogo');
    assert.equal(registro.resultado, 'falha');
    assert.equal(registro.etapa, 'conectar');
    assert.equal(registro.id, resultado.errorId);
    assert.equal(typeof registro.ms, 'number');
    for (const texto of ['segredo', 'usuario', 'endereco-inexistente']) {
      assert.ok(!doCatalogo[0].includes(texto), `o log não pode ter "${texto}"`);
      assert.ok(!JSON.stringify(resultado).includes(texto));
    }
  } finally {
    console.error = error;
    console.info = info;
  }
});
