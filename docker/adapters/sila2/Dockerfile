# SiLA 2 Adapter Dockerfile
# Exposes Execution Node Unit Operations via SiLA 2 protocol

FROM python:3.11-slim

WORKDIR /app

# Install dependencies
COPY pyproject.toml .
RUN pip install --no-cache-dir -e ".[sila2]"

# Copy source
COPY src/ src/

# Expose SiLA 2 gRPC port
EXPOSE 50051

# Run the SiLA 2 adapter
# CMD ["python", "-m", "execution_node.adapters.sila2"]
CMD ["echo", "SiLA 2 adapter not yet implemented"]
