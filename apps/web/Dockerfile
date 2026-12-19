# syntax=docker/dockerfile:1

FROM node:22-alpine AS deps

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci


FROM node:22-alpine AS builder

WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1

COPY --from=deps /app/node_modules ./node_modules
COPY . .

# Only needed for the build; runtime receives DOCUFLOW_API_URL from compose.
ARG DOCUFLOW_API_URL=http://127.0.0.1:8000
ENV DOCUFLOW_API_URL=${DOCUFLOW_API_URL}

# NEXT_PUBLIC_* values are inlined into the browser bundle at build time.
# compose.prod.yaml passes the production Google client ID as a build arg.
ARG NEXT_PUBLIC_GOOGLE_CLIENT_ID=""
ENV NEXT_PUBLIC_GOOGLE_CLIENT_ID=${NEXT_PUBLIC_GOOGLE_CLIENT_ID}

RUN npm run build


FROM node:22-alpine AS runtime

WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

# Apply Alpine security updates and drop npm/corepack from the runtime stage
# (not needed to run server.js; also removes their bundled dependencies).
RUN apk upgrade --no-cache \
    && rm -rf /usr/local/lib/node_modules \
        /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack \
    && addgroup -S -g 1001 docuflow \
    && adduser -S -u 1001 -G docuflow docuflow

COPY --from=builder /app/public ./public
COPY --from=builder --chown=docuflow:docuflow /app/.next/standalone ./
COPY --from=builder --chown=docuflow:docuflow /app/.next/static ./.next/static

USER docuflow
EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD node -e "fetch('http://127.0.0.1:3000/api/health').then(r=>{if(!r.ok)process.exit(1)}).catch(()=>process.exit(1))"

CMD ["node", "server.js"]
