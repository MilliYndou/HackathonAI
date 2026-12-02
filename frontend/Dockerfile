FROM nginxinc/nginx-unprivileged:1.29-alpine@sha256:0c79d56aee561a1d81c63f00eee5fb5fe29279560cdc55e91425133104c7fbe6

COPY index.html styles.css app.js /usr/share/nginx/html/
COPY data /usr/share/nginx/html/data

EXPOSE 8080
