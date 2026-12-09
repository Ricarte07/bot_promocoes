// A foto da lista na CDN: leitura boa fica guardada 60 s, falha nunca é guardada,
// e resposta estranha vira tela de falha em vez de quebrar o painel.
// Rodar em web com Node 24: node --experimental-strip-types --test tests/foto.test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { registerHooks } from 'node:module';

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.startsWith('.') && !/\.[a-z]+$/i.test(specifier) && !context.parentURL?.includes('/node_modules/')) return nextResolve(`${specifier}.ts`, context);
    return nextResolve(specifier, context);
  },
});
const { cabecalhosDaFoto, catalogoComFalha, lerResposta } = await import('../lib/catalog/foto.ts');

const BOM = { products: [], source: 'postgres', error: false, loadedAt: '2026-12-09T12:00:00.000Z', lastCollection: null, errorId: null };

test('leitura boa fica 60 s na CDN e o navegador sempre confere', () => {
  const h = cabecalhosDaFoto(BOM);
  assert.equal(h['Vercel-CDN-Cache-Control'], 'max-age=60, stale-while-revalidate=240');
  assert.match(h['Cache-Control'], /max-age=0/);
});

test('leitura com falha não vai pra CDN', () => {
  const h = cabecalhosDaFoto({ ...BOM, error: true, errorId: 'abc' });
  assert.deepEqual(h, { 'Cache-Control': 'no-store' });
});

test('resposta válida passa como veio', () => {
  assert.equal(lerResposta(BOM), BOM);
  const falha = { ...BOM, error: true, errorId: 'abc' };
  assert.equal(lerResposta(falha).errorId, 'abc');
});

test('resposta estranha vira falha sem dados', () => {
  const agora = new Date('2026-12-09T13:00:00Z');
  for (const corpo of [null, 'x', {}, { products: 'a', loadedAt: 'x', error: false }, { products: [], error: false }]) {
    assert.deepEqual(lerResposta(corpo, agora), catalogoComFalha(agora));
  }
  assert.equal(catalogoComFalha(agora).error, true);
  assert.equal(catalogoComFalha(agora).products.length, 0);
});
