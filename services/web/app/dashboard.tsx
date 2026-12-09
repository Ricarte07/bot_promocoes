'use client';

import { useEffect, useState, useTransition } from 'react';
import { useRouter } from 'next/navigation';
import Link from 'next/link';
import Brand from './brand';
import ThemeToggle from './theme-toggle';
import { useRelogio } from './use-relogio';
import type { Catalog, Product } from '../lib/catalog/types';
import { catalogView, timeLine } from '../lib/catalog/view';
import ProductCard from '../components/catalog/product-card';
import ProductHistory from '../components/catalog/product-history';
import CatalogStats from '../components/catalog/catalog-stats';
import ProductFilters from '../components/catalog/product-filters';
import {
  EMPTY_FILTERS,
  filterProducts,
  hasInvalidPriceRange,
  sortByLowestPrice,
  sortProducts,
  type ProductFilters as Filters,
  type SortOrder,
} from '../lib/products/selectors';

// A página abre no que importa: as promoções que o bot decidiu, as maiores primeiro.
const INITIAL_FILTERS: Filters = { ...EMPTY_FILTERS, show: 'promocoes' };
// Quantas linhas aparecem de cada vez: o catálogo inteiro passa de 800 produtos.
const PAGE_SIZE = 50;
// Com a página aberta, os dados são relidos do banco depois deste tempo. O bot grava
// a cada rodada (~10 min), então 5 min mantém a tela no máximo uma rodada atrás.
const ATUALIZAR_A_CADA_MS = 5 * 60_000;
export default function Dashboard({ catalog }: { catalog: Catalog }) {
  const [section, setSection] = useState('Produtos');
  const [filters, setFilters] = useState<Filters>(INITIAL_FILTERS);
  const [order, setOrder] = useState<SortOrder>('desconto');
  const [limit, setLimit] = useState(PAGE_SIZE);
  const [selected, setSelected] = useState('');
  const [pending, startTransition] = useTransition();
  const router = useRouter();
  // Mudar a seleção volta para a primeira página da lista.
  function clearFilters() {
    setFilters(EMPTY_FILTERS);
    setLimit(PAGE_SIZE);
  }
  function changeFilter(field: keyof Filters, value: string) {
    setFilters((current) => ({ ...current, [field]: value }));
    setLimit(PAGE_SIZE);
  }
  function changeOrder(value: SortOrder) {
    setOrder(value);
    setLimit(PAGE_SIZE);
  }
  function showHistory(product: Product) {
    setSelected(`${product.store}:${product.id}`);
    setSection('Histórico');
  }

  // A última leitura que deu certo: se uma atualização automática falhar, a tela
  // continua com ela (e avisa) em vez de trocar tudo por uma mensagem de erro.
  const [lastGood, setLastGood] = useState<Catalog | null>(catalog.error ? null : catalog);
  if (!catalog.error && catalog !== lastGood) setLastGood(catalog);
  const view = catalogView(catalog, lastGood);
  const products = view.kind === 'dados' ? view.catalog.products : [];
  const dataTime = timeLine(view);
  // Relógio para "visto há X" e para o corte de 24 h: começa na hora em que o servidor
  // consultou a fonte e anda enquanto a página está aberta.
  const loadedAt = Date.parse(catalog.loadedAt);
  const now = useRelogio(loadedAt);
  const invalidRange = hasInvalidPriceRange(filters);
  const filtered = sortProducts(filterProducts(products, filters, now), order, now);
  const visible = filtered.slice(0, limit);
  const priced = sortByLowestPrice(filtered);
  const chosen =
    filtered.find((p) => `${p.store}:${p.id}` === selected) ?? filtered[0];
  const chosenIndex = chosen ? filtered.indexOf(chosen) : -1;
  function navigateHistory(direction: number) {
    const product = filtered[chosenIndex + direction];
    if (product) setSelected(`${product.store}:${product.id}`);
  }
  const refresh = () => startTransition(() => router.refresh());

  // Relê os dados sozinho quando passam de 5 min, mas só com a aba à vista: uma aba
  // esquecida em segundo plano não fica consultando o banco. Ao voltar para a aba,
  // se os dados estiverem velhos, atualiza na hora. Filtros e seleção continuam.
  useEffect(() => {
    if (pending) return;
    const talvezAtualizar = () => {
      if (document.visibilityState === 'visible' && Date.now() - loadedAt >= ATUALIZAR_A_CADA_MS) {
        startTransition(() => router.refresh());
      }
    };
    const id = setInterval(talvezAtualizar, 30_000);
    document.addEventListener('visibilitychange', talvezAtualizar);
    return () => {
      clearInterval(id);
      document.removeEventListener('visibilitychange', talvezAtualizar);
    };
  }, [loadedAt, pending, router]);
  return (
    <>
      <a href="#content" className="skip">
        Pular para o conteúdo
      </a>
      <header>
        <div className="header-inner">
          <Link href="/" className="brand" aria-label="Bufos Promo início">
            <Brand tagline />
          </Link>
        <nav className="section-nav" aria-label="Seções do painel">
          {['Produtos', 'Histórico'].map((s) => (
            <button
              key={s}
              aria-current={section === s ? 'page' : undefined}
              onClick={() => setSection(s)}
            >
              {s}
              {s === 'Produtos' && view.kind !== 'falha' && <span>{products.length}</span>}
            </button>
          ))}
        </nav>
          <div className="header-actions">
            <ThemeToggle />
          </div>
        </div>
      </header>
      <main id="content">
        <div className="intro">
          <div>
            <p className="eyebrow">MONITORAMENTO DE PREÇOS</p>
            <h1>
              Acompanhe cada preço<span>.</span>
            </h1>
          </div>
          <div className="refresh-area">
            <button className="refresh" onClick={refresh} disabled={pending}>
              {pending ? 'Atualizando…' : '↻ Atualizar dados'}
            </button>
            <small
              className={view.kind === 'dados' && view.refreshFailedAt ? 'data-time warning' : 'data-time'}
              role="status"
            >
              {pending
                ? 'Buscando os dados mais recentes…'
                : dataTime && `${dataTime} · atualiza sozinho a cada 5 min`}
            </small>
          </div>
        </div>
        {view.kind === 'dados' && (
          <CatalogStats products={products} filtered={filtered} priced={priced} now={now} />
        )}
        {view.kind === 'falha' ? (
          <section className="empty error" role="alert">
            <h2>Não foi possível carregar agora</h2>
            <p>Tente novamente em alguns instantes.</p>
            <button onClick={refresh} disabled={pending}>
              Tentar novamente
            </button>
            {view.errorId && <small className="error-id">Código da falha: {view.errorId}</small>}
          </section>
        ) : view.kind === 'vazio' ? (
          <section className="empty">
            <h2>Nenhum produto ainda</h2>
            <p>Os produtos aparecem aqui depois da primeira coleta do bot.</p>
          </section>
        ) : (
          <>
            <ProductFilters
              products={products}
              filters={filters}
              order={order}
              onChange={changeFilter}
              onOrderChange={changeOrder}
              onClear={clearFilters}
            />
            {invalidRange && (
              <p role="alert" className="error">
                O preço mínimo deve ser menor ou igual ao máximo.
              </p>
            )}
            <p className="result-count" role="status">
              {filtered.length} {filters.show === 'promocoes' ? 'promoções do bot' : 'produtos encontrados'}
              {filtered.length > visible.length && section === 'Produtos' && ` · mostrando ${visible.length}`}
              {(filters.minimum || filters.maximum || filters.discount) &&
                ' · Produtos sem o dado filtrado ficam fora da seleção.'}
            </p>
            {section === 'Produtos' &&
              (filtered.length ? (
                <>
                <div className="product-table-wrap" tabIndex={0} role="region" aria-label="Lista de produtos">
                  {/* Os papéis explícitos mantêm a tabela legível para leitores de tela
                      quando o CSS do celular transforma as linhas em cartões. */}
                  <table className="product-table" role="table">
                    <caption className="sr-only">Produtos monitorados e seus últimos preços registrados</caption>
                    <thead role="rowgroup"><tr role="row"><th role="columnheader" scope="col">Produto</th><th role="columnheader" scope="col">Loja</th><th role="columnheader" scope="col">Preço atual</th><th role="columnheader" scope="col">Cupom</th><th role="columnheader" scope="col">Desconto</th><th role="columnheader" scope="col">Ações</th></tr></thead>
                    <tbody role="rowgroup">
                  {visible.map((p) => (
                    <ProductCard
                      key={`${p.store}:${p.id}`}
                      product={p}
                      now={now}
                      onShowHistory={showHistory}
                    />
                  ))}
                    </tbody>
                  </table>
                </div>
                {filtered.length > visible.length && (
                  <div className="load-more">
                    <button type="button" onClick={() => setLimit((current) => current + PAGE_SIZE)}>
                      Mostrar mais {Math.min(PAGE_SIZE, filtered.length - visible.length)}
                    </button>
                    <span>{visible.length} de {filtered.length}</span>
                  </div>
                )}
                </>
              ) : (
                <div className="empty">
                  <h2>Nenhum produto corresponde aos filtros</h2>
                  <p>Experimente ampliar a faixa de preços ou limpar a seleção.</p>
                  <button onClick={clearFilters}>Limpar filtros</button>
                </div>
              ))}
            {section === 'Histórico' && (
              <>
                {chosen ? (
                  <>
                    <div className="history-navigation">
                      <label className="history-selector">
                        Selecionar produto
                        <select
                          value={`${chosen.store}:${chosen.id}`}
                          onChange={(e) => setSelected(e.target.value)}
                        >
                          {filtered.map((p) => (
                            <option
                              key={`${p.store}:${p.id}`}
                              value={`${p.store}:${p.id}`}
                            >
                              {p.label} · {p.store}
                            </option>
                          ))}
                        </select>
                      </label>
                      <div className="history-navigation-actions" role="group" aria-label="Trocar produto do histórico">
                        <button
                          onClick={() => navigateHistory(-1)}
                          disabled={chosenIndex <= 0}
                        >
                          ← Anterior
                        </button>
                        <span role="status">{chosenIndex + 1} de {filtered.length}</span>
                        <button
                          onClick={() => navigateHistory(1)}
                          disabled={chosenIndex >= filtered.length - 1}
                        >
                          Próximo →
                        </button>
                      </div>
                      <p className="history-navigation-hint">Use a busca acima para encontrar um produto pelo nome.</p>
                    </div>
                    <ProductHistory product={chosen} version={catalog.loadedAt} />
                  </>
                ) : (
                  <div className="empty">
                    <h2>Nenhum produto na seleção</h2>
                    <p>
                      Limpe os filtros para consultar os produtos disponíveis.
                    </p>
                    <button onClick={clearFilters}>Limpar filtros</button>
                  </div>
                )}
              </>
            )}
          </>
        )}
        <footer>
          <span className="brand">
            <Brand />
          </span>
          <p>Dados disponíveis, decisões mais conscientes.</p>
          <span>Valores sujeitos a alteração na loja.</span>
        </footer>
      </main>
    </>
  );
}
