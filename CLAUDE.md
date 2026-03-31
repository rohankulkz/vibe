# ashr vibe — Coding Environment

## Architecture
- `vibe.py` — Python HTTP server (port 8200) + WebSocket PTY server (port 8201). No dependencies except `websockets`.
- `index.html` — Single-file SPA: music player, aura visualizer, xterm.js terminals, live preview panel.

## Key Systems

### Live Preview Panel
- Claude posts `POST /api/open-preview` with `{"path":"/absolute/path"}` after editing files → frontend polls and renders in iframe/code view.
- **Push Content**: `POST /api/push-content` accepts structured data `{"title":"...", "items":[...]}` and renders dark-themed HTML in the preview panel.
  - Supported item types: `text`, `heading`, `image` (src + caption), `code`, `list` (items array), `table` (headers + rows), `metric` (label + value + color), `divider`
  - Served as HTML at `GET /api/live-content-html`, timestamp at `GET /api/live-content`
  - Frontend detects `__content__` as special preview path, checks timestamp for updates.
- Use push-content proactively to surface relevant info, images, analysis results, directory structures during conversation.

### Spotify Integration
- Full OAuth2 flow, token persistence in `.spotify_tokens.json`
- Endpoints: `/api/spotify/status`, `/api/spotify/play`, `/api/spotify/pause`, `/api/spotify/next`, `/api/spotify/prev`, `/api/spotify/volume`, `/api/spotify/shuffle`, `/api/spotify/queue`
- Client-side progress interpolation, 3s server-side cache

### Aura System
- Extracts colors from album art → animated radial gradient blobs on canvas
- Audio reactivity via Web Audio API mic capture → FFT → state machine (CALM/BUILD/FLASH/STROBE)

### Terminal System
- Multiple xterm.js terminals (Claude or shell) via WebSocket → PTY fork
- Supports resize, reconnect on disconnect

## Important Notes
- DO NOT restart the server yourself — tell the user and let them do it.
- The `ashr_website` repo lives at `/Users/rohan/ashr_labs/ashr_website/` (moved from `/Users/rohan/`), remote: `git@github.com:rohankulkz/ashr_website.git`
