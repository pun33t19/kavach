# The Kavach documentation site: static pages built by docs/site/build.py, served by nginx on Cloud Run.
# The unprivileged nginx image runs as uid 101 and listens on 8080, so the container never runs as root.
FROM nginxinc/nginx-unprivileged:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY public/ /usr/share/nginx/html/
USER 101
