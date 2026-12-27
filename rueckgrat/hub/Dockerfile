FROM python:3.11-slim

WORKDIR /hub

RUN useradd -m hubuser \
 && mkdir -p /hub/images /hub/voices /hub/db /hub/files /hub/smb \
 && chown -R hubuser:hubuser /hub

COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --index-url https://download.pytorch.org/whl/cpu torch && \
    pip install -r requirements.txt

# #263 the project index's tree-sitter grammars: tree-sitter-language-pack downloads a grammar on first use, the
# common ones are fetched here into the image (the others on first use, when the hub has internet)
ENV TREE_SITTER_LANGUAGE_PACK_CACHE_DIR=/hub/grammars
RUN python -c "import tree_sitter_language_pack as p; [p.get_language(n) for n in ('python', 'c', 'cpp', 'javascript', 'typescript', 'tsx', 'java', 'go', 'rust', 'csharp', 'kotlin', 'swift', 'ruby', 'php', 'lua', 'bash')]" && \
    chown -R hubuser:hubuser /hub/grammars

# headless chromium for javascript pages (fetch_url browser fallback), ~+800 MB
COPY requirements_browser.txt .
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN --mount=type=cache,target=/root/.cache/pip \
    apt-get update && apt-get install -y --no-install-recommends libatomic1 openssl && \
    pip install -r requirements_browser.txt && \
    playwright install --with-deps --only-shell chromium && \
    rm -rf /var/lib/apt/lists/*

# Noto fonts for the offline map's place names in every script, Latin to CJK, ~+135 MB of which ~90 MB CJK
RUN apt-get update && apt-get install -y --no-install-recommends fonts-noto-core fonts-noto-cjk && \
    rm -rf /var/lib/apt/lists/*

# #325 cups-client (lp, lpstat): the print tool sends jobs to the hub machine's CUPS over its socket
# /run/cups/cups.sock, mounted into the container
RUN apt-get update && apt-get install -y --no-install-recommends cups-client && \
    rm -rf /var/lib/apt/lists/*

# mermaid.js draws the diagrams of the pdfs and of the chat's mermaid blocks in chromium (utils/document_render.py), ~6 MB
ADD --chmod=644 --checksum=sha256:c0891e4c0413d0710ad193b431d8cbbe9d031636e51c467d11daa4721ba22094 \
    https://cdn.jsdelivr.net/npm/mermaid@12.4.0/dist/mermaid.min.js /hub/assets/mermaid.min.js
RUN chmod 755 /hub/assets

COPY app app

USER hubuser

EXPOSE ${HUB_PORT}
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${HUB_PORT}"]