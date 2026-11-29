FROM caddy:latest

COPY Caddyfile /etc/caddy/Caddyfile
# the install's certificate is mounted at run time (compose), not baked into the image
RUN mkdir -p /etc/caddy/certs

EXPOSE 80 443
