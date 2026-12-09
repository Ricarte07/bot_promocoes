# Painel: como a lista é carregada

1. A página é fixa e busca a lista em `/api/catalogo`.
2. A Vercel guarda essa resposta por 60 s (e entrega a anterior por mais 4 min
   enquanto busca uma nova). O banco é lido no máximo uma vez por minuto, não
   importa quantas pessoas abram o painel. Leitura com erro nunca é guardada.
3. O histórico de preço de um produto só é lido quando ele é aberto
   (`/api/historico`).
4. Filtros, ordenação, busca e os números do topo rodam no navegador.

## Paginação no banco (adiada)

O parecer técnico pediu filtros e páginas feitos no banco. Ficou para depois, de
propósito. Com os passos acima, em dezembro de 2026 (cerca de 1.260 produtos) a lista
pesa uns 110 KB comprimida e não pesa no banco. Levar os filtros para o banco faria
cada filtro e cada letra da busca esperar uma ida ao servidor, tiraria o proveito do
cache de 1 minuto e obrigaria a reescrever em SQL as regras de promoção, o corte de
24 h e a busca sem acento, com risco de o painel e o bot discordarem.

Vale fazer quando o catálogo passar de uns 5 mil produtos ou a lista passar de 400 KB
comprimida. Nesse ponto: `/api/catalogo?pagina=&loja=&busca=&ordem=` com páginas de 50,
números do topo calculados numa consulta agregada e a aba Histórico navegando por
página.
