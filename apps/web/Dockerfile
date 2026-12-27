FROM node:26.13.0-bookworm-slim AS build
WORKDIR /web
COPY package*.json ./
RUN npm ci
COPY . .
RUN npm run typecheck && npm run build
FROM nginx:1.28.0-alpine
COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=build /web/dist /srv
USER 65532:65532
ENTRYPOINT ["nginx","-g","daemon off;"]
