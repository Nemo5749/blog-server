FROM node:24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-fund
COPY astro.config.mjs tsconfig.json ./
COPY public/ ./public/
COPY assets/design/soup-pot/ ./assets/design/soup-pot/
COPY assets/design/post-backdrops/ ./assets/design/post-backdrops/
COPY src/ ./src/
ARG SITE_URL=http://localhost:8080
RUN SITE_URL="$SITE_URL" npm run build

FROM caddy:alpine
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist/ /srv/
