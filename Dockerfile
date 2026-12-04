FROM node:22-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY index.html vite.config.js tsconfig.json ./
COPY src ./src
RUN npm run build
FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY deploy/nginx.conf.template /etc/nginx/nginx.conf.template
COPY deploy/configure-nginx.sh /docker-entrypoint.d/19-configure-nginx.sh
COPY deploy/runtime-config.js.template /etc/nginx/templates/runtime-config.js.template
RUN sed -i 's/\r$//' /docker-entrypoint.d/19-configure-nginx.sh \
    && chmod +x /docker-entrypoint.d/19-configure-nginx.sh
ENV NGINX_ENVSUBST_OUTPUT_DIR=/usr/share/nginx/html

