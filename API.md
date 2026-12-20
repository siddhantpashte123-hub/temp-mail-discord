# Bluebox HTTP API

Base URL for this deployment: `https://mail.bluex.bond`

The API is intended for server-side bots and automation. It uses ordinary HTTP and JSON; no SDK or API key is required. Requests from a browser on another origin are not guaranteed to work (CORS is not enabled). A bot or automation runner can call these endpoints directly from its server.

> **Privacy:** Mailboxes are keyless. Anyone who knows an exact address can read its messages. Do not use this API for private mail, passwords, banking, or sensitive verification. Do not publish mailbox addresses.

## Discover the API

- `GET /api` — endpoint links and basic usage notes.
- `GET /api/openapi.json` — OpenAPI 3.1 specification.
- `GET /api/config` — configured domains.
- `GET /health` — service health.

## Endpoints

### Get configured domains

```http
GET /api/config
```

Example:

```json
{"domains":["bluex.bond","grabmail.io"]}
```

### Read a mailbox

```http
GET /api/mailbox?address=hi%40bluex.bond
```

Pass the full email address as the `address` query parameter. The service returns the upstream mailbox JSON, including available messages.

### Read a message

```http
GET /api/message/{message_id}?mailbox=hi%40bluex.bond
```

The `mailbox` query parameter is required. The response is the upstream message JSON.

### Delete a message

```http
DELETE /api/message/{message_id}?mailbox=hi%40bluex.bond
```

The `mailbox` query parameter is required. A successful deletion returns JSON, commonly `{"ok":true}`.

## Examples

### curl

```bash
BASE='https://mail.bluex.bond'
ADDRESS='hi@bluex.bond'

curl -fsS "$BASE/api/config"
curl -fsSG "$BASE/api/mailbox" --data-urlencode "address=$ADDRESS"
```

Read or delete a message using an ID returned by the mailbox response:

```bash
MESSAGE_ID='replace-with-message-id'
curl -fsSG "$BASE/api/message/$MESSAGE_ID" --data-urlencode "mailbox=$ADDRESS"
curl -fsS -X DELETE "$BASE/api/message/$MESSAGE_ID?mailbox=$(python3 -c 'import urllib.parse,sys; print(urllib.parse.quote(sys.argv[1], safe=""))' "$ADDRESS")"
```

### Python

```python
import requests

base = "https://mail.bluex.bond"
address = "hi@bluex.bond"

config = requests.get(f"{base}/api/config", timeout=15).json()
mailbox = requests.get(
    f"{base}/api/mailbox", params={"address": address}, timeout=20
).json()
print("Configured domains:", config["domains"])
for message in mailbox.get("messages", []):
    print(message.get("id"), message.get("subject"))
```

## Errors and usage limits

Responses use standard HTTP status codes. Common cases include `400` for invalid/disabled addresses, `404` for an unknown domain or missing mailbox/message, `429` when rate-limited, and `502`/`503` for upstream or startup problems. Error responses include a readable text message.

The web process enforces a shared cap of 700 upstream API requests per UTC day and spaces requests to respect upstream limits. This is a per-process guard, not a per-client quota or a guarantee of service availability. Avoid tight polling loops; fetch only when needed and back off after `429` responses.
