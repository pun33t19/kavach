# The Kavach documentation site: static pages built by docs/site/build.py, served by nginx on Cloud Run.
FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY public/ /usr/share/nginx/html/
