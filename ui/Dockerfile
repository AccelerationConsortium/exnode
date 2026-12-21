# =============================================================================
# ExNodeFactory UI - Multi-stage Docker Build
# =============================================================================
# Stage 1: Build the React application
# Stage 2: Serve with Nginx (with environment variable support)
# =============================================================================

# -----------------------------------------------------------------------------
# Stage 1: Build
# -----------------------------------------------------------------------------
FROM node:20-alpine AS build

WORKDIR /app

# Install dependencies first (better layer caching)
COPY package.json ./
RUN npm install --no-audit --no-fund --loglevel=warn

# Copy source files
COPY tsconfig*.json vite.config.ts index.html ./
COPY postcss.config.js tailwind.config.ts components.json ./
COPY public ./public
COPY src ./src

# Force cache invalidation to pick up source changes
RUN date

# Build for production — Vite inlines VITE_* from .env*; ENV alone is unreliable in the Docker build
# (no repo-root .env in this context). Compose build args set ARG values from your host .env.
ARG VITE_API_URL=/api
# Empty: the UI shows the browser's own zone (src/lib/datetime.ts).
ARG VITE_LAB_TIMEZONE=
RUN printf "VITE_API_URL=%s\nVITE_LAB_TIMEZONE=%s\n" \
    "$VITE_API_URL" \
    "$VITE_LAB_TIMEZONE" > .env.production && \
    npm run build

# -----------------------------------------------------------------------------
# Stage 2: Production (Nginx)
# -----------------------------------------------------------------------------
FROM nginx:1.27-alpine

# Labels
LABEL org.opencontainers.image.title="ExNodeFactory UI"
LABEL org.opencontainers.image.description="Control Panel for ExNodeFactory Execution Nodes"

# Default environment variables (can be overridden at runtime)
ENV EXNODE_API_HOST=host.docker.internal
ENV EXNODE_API_PORT=8881

# Copy nginx configuration as a template
COPY nginx.conf /etc/nginx/nginx.conf.template

# Copy built application
COPY --from=build /app/dist /usr/share/nginx/html

# Create directories and set permissions
RUN chown -R nginx:nginx /usr/share/nginx/html && \
    chown -R nginx:nginx /var/cache/nginx && \
    chown -R nginx:nginx /var/log/nginx && \
    touch /var/run/nginx.pid && \
    chown -R nginx:nginx /var/run/nginx.pid && \
    chown nginx:nginx /etc/nginx/nginx.conf.template

# Expose port
EXPOSE 8080

# Health check
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD wget --no-verbose --tries=1 --spider http://127.0.0.1:8080/health || exit 1

# Use envsubst to replace environment variables in nginx.conf at startup
CMD ["/bin/sh", "-c", "envsubst '\\${EXNODE_API_HOST} \\${EXNODE_API_PORT}' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && nginx -g 'daemon off;'"]