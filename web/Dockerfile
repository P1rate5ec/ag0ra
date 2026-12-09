# Agora web app. Listens on :3000. NEXT_PUBLIC_* values are read at request time (see src/lib/config.ts),
# so the same image works for any domain.
# Node is pinned to web/.nvmrc (audit Kimi H9: the locked test/build toolchain needs ^22.22.2 || ^24.15.0).
ARG NODE_VERSION=22.23.5
FROM node:${NODE_VERSION}-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json .npmrc .nvmrc ./
COPY scripts/check-node.mjs ./scripts/
RUN node scripts/check-node.mjs && npm ci

FROM node:${NODE_VERSION}-alpine AS build
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM node:${NODE_VERSION}-alpine
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000
COPY --from=build /app/package.json /app/package-lock.json ./
COPY --from=build /app/node_modules ./node_modules
COPY --from=build /app/.next ./.next
COPY --from=build /app/public ./public
USER node
EXPOSE 3000
CMD ["npx", "next", "start", "-p", "3000"]
