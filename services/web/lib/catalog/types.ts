// Contratos compartilhados: descrevem os dados, sem acessar banco ou arquivos.
export type Observation = { price: number; date: string };
export type DiscountOrigin = 'referencia' | 'menor_30_dias' | 'preco_de_loja';
export type Product = {
  id: string;
  store: string;
  url: string;
  label: string;
  price: number | null;
  reference: number | null;
  listPrice?: number | null;
  // Última vez que o scraper viu o produto (ofertas.atualizada_em).
  updated: string | null;
  // Primeira coleta, mudanças de preço e a última visita. Do banco, vem só quando o
  // produto é aberto no Histórico (/api/historico); undefined = ainda não carregado.
  history?: Observation[];
  coupon?: string | null;
  couponDiscount?: number | null;
  finalPrice?: number | null;
  // O veredito do bot (ofertas.em_promocao): as mesmas regras que decidem o Telegram.
  onSale?: boolean;
  // Por que é promoção e quanto, segundo as regras do bot (ofertas.base_desconto e
  // ofertas.desconto_percentual); null fora de promoção ou antes da primeira rodada.
  discountOrigin?: DiscountOrigin | null;
  botDiscount?: number | null;
};
export type Catalog = {
  products: Product[];
  source: 'json' | 'postgres';
  error: boolean;
  // Quando o servidor consultou a fonte, com sucesso ou não: base fixa para "visto há X",
  // igual no servidor e no navegador, e para saber quando atualizar de novo.
  loadedAt: string;
  // A coleta mais recente do bot (a maior ofertas.atualizada_em). É outra hora: o bot pode
  // estar parado há dias e o painel ter consultado agora. null sem dado de coleta.
  lastCollection: string | null;
  // Código curto da leitura que falhou, o mesmo do log do servidor; null quando deu certo.
  errorId: string | null;
};
