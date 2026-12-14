# Deploy to a server

1. Get the project onto the server. Either clone it there (`git clone <repository url> doclens`),
   or copy it from your computer, which leaves out secrets, `data/` and build folders:

   ```bash
   rsync -av --exclude-from=.dockerignore ./ user@server:doclens/
   ```

2. On the server, in `doclens/`, create `.env.local` with your keys, and set `AUTH_EMAIL` and
   `AUTH_PASSWORD`. Without them anyone who can reach the server can read your documents and spend
   your quotas. Put a value that contains `$` in single quotes, or Compose drops part of it.

To let visitors try it on the example manual without your login, add `GUEST_MODE=true` to
`.env.local`. The manual is indexed once at startup; see [Guests](LIMITS.md#guests) first.

Then pick one of the two. Both need Docker Compose 2.24 or newer (use `docker-compose` if that is
what the server has).

### With a domain name and HTTPS, behind nginx

The site and the API share one address, and the two containers accept connections from the server
itself only.

1. Put this in `.env` next to `docker-compose.yml`. Keep the file: without it Compose falls back to
   ports 3000 and 8000 and builds a `localhost` address into the web app.

   ```bash
   BIND_IP=127.0.0.1
   PUBLIC_API_URL=/api
   FORWARDED_ALLOW_IPS=*
   ```

   If 8000 or 3000 is taken on the server, add `API_PORT` and `WEB_PORT`.
2. Start it: `docker compose up -d --build`.
3. Install [deploy/nginx.conf](../deploy/nginx.conf) as described at its top.
4. Point the domain at the server, then add HTTPS: `sudo certbot --nginx -d your.domain`.

### By IP address, on a home network or VPN

Start it with the address you will type in the browser, then open that address on port 3000. Ports
3000 and 8000 must be reachable.

```bash
PUBLIC_HOST=192.168.1.50 docker compose up -d --build
```

`PUBLIC_HOST` is built into the web app and is the only origin the API accepts, so use the same
address in the browser, and rebuild if it changes. This is plain HTTP: do not expose it to the
internet.

To update either setup, run `git pull` (or copy again) and `docker compose up -d --build`. To stop:
`docker compose down`.
