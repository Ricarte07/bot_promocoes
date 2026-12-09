# Notifier do Bufos Promo. Construído pelo docker-compose.yml da raiz (contexto = raiz).
FROM golang:1.27-alpine AS build
WORKDIR /src
COPY services/notifier/go.mod services/notifier/go.sum ./
RUN go mod download
COPY services/notifier/ .
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /notifier ./cmd/notifier

FROM alpine:3.22
# ca-certificates: o Telegram é HTTPS.
RUN apk add --no-cache ca-certificates && adduser -S -u 10001 bot
COPY --from=build /notifier /usr/local/bin/notifier
COPY --chmod=755 docker/entrypoint.sh /entrypoint.sh
USER bot
ENTRYPOINT ["/entrypoint.sh"]
# As variáveis vêm do compose (env_file); não há .env dentro da imagem.
CMD ["notifier", "-env", "/nao-existe/.env"]
