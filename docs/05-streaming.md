# 5. Streaming

A Claude paper takes 1 to 2 minutes to write. Streaming shows the person the paper as it is written,
section by section, instead of a spinner.

It works on the four consultation calls (`POST /v1/consultations`, `…/answers`, `…/messages`,
`…/upgrade`). Add `?stream=1`, or send `Accept: text/event-stream`. The response is then a stream of
[server-sent events](https://html.spec.whatwg.org/multipage/server-sent-events.html) instead of one JSON
body.

## The events

Each event is `event: <name>` and `data: <one line of JSON>`, followed by a blank line:

```
event: progress
data: {"stage": "writing", "engine": "claude", "reason": "not_covered", "articles": 6, "judgments": 3}

event: partial
data: {"report": {"title": "مطالبة بمبلغ", "assessment": {"level": "conditional", "reason": "…"}, "summary": "…"}}

event: partial
data: {"report": {"title": "…", "summary": "…", "law": [{"explain": "…", "articles": [...]}]}}

event: paper
data: {"n": 1}

event: done
data: {"id": "c_…", "status": "answered", "papers": [...], "...": "the consultation, as without streaming"}
```

| event | data | |
|---|---|---|
| `progress` | `{"stage": "writing", "engine", "reason", "articles", "judgments"}` | The paper is being written: by which engine, why (the `routing.reason`), and how many articles and rulings it has. Show «جارٍ إعداد الورقة…». |
| `progress` | `{"stage": "fallback", "engine": "mizan", "reason": "claude_failed"}` | `auto` only: Claude failed, so Mizan's paper follows. Discard what the partials showed. |
| `partial` | `{"report": {...}}` | Claude only, about twice a second: the paper so far, with the same fields as `report`, citations already checked. Each partial replaces the previous one; redraw from it. |
| `paper` | `{"n": 1}` | The paper is complete. |
| `done` | the consultation | The final result, exactly what the same call returns without streaming. **Use this one.** |
| `error` | `{"error": {"code", "message", "status"}}` | The call failed. `status` is the HTTP status it would have had. The stream ends. |

Every stream ends with exactly one `done` or one `error`. Mizan's papers produce `progress`, `paper` and
`done` at once. A call that returns questions (no paper yet) produces `done` only.

Some errors come back as an ordinary JSON response with its HTTP status, before any event:

- a missing or wrong key;
- a missing `X-User-Id`;
- an invalid body;
- an unknown consultation id;
- the engine down.

Once the stream has started (HTTP 200), errors arrive as the `error` event.

## Reading the stream

`EventSource` cannot send a POST body or headers, so use `fetch` and read the body.

```ts
async function streamCall(path: string, body: unknown, on: (event: string, data: any) => void) {
  const res = await fetch(`${MIZAN}${path}?stream=1`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${KEY}`, 'X-User-Id': userId, 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const { error } = await res.json();          // an error before the stream started
    throw Object.assign(new Error(error.message), { code: error.code, status: res.status });
  }
  const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let end: number;
    while ((end = buffer.indexOf('\n\n')) >= 0) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const event = /^event: (.*)$/m.exec(block)?.[1] ?? 'message';
      const data = /^data: (.*)$/m.exec(block)?.[1];
      on(event, data ? JSON.parse(data) : null);
    }
  }
}

await streamCall(`/v1/consultations/${id}/answers`, { answers }, (event, data) => {
  if (event === 'progress') showWriting(data.engine);
  if (event === 'partial') renderReport(data.report);        // draw from report (the html comes with done)
  if (event === 'done') showConsultation(data);              // the final paper: papers.at(-1)
  if (event === 'error') showError(data.error.message);
});
```

- **In your backend:** if your backend sits between the app and Mizan, pass the stream through unchanged,
  with the same headers, and don't buffer it.
- **In NestJS:** `MizanEngineClient.answerStream(...)` returns a web `Response`. Returning it from a route
  passes the stream on as it arrives. To read the events in your own code:

  ```ts
  for await (const e of MizanEngineClient.events(await this.mizan.answerStream(user.id, id, { answers }))) {
    if (e.event === 'done') return e.data;   // the consultation
  }
  ```

- **On mobile:** read the response body line by line (OkHttp, `URLSession.bytes`), or skip streaming and
  wait for the JSON, with a timeout of at least 5 minutes.

## Proxies and timeouts

- **nginx** buffers responses by default, which holds the events back until the end. The API sends
  `X-Accel-Buffering: no`, and nginx honours it. If you use another proxy, turn buffering off for
  `/v1/consultations`.

  ```nginx
  location /v1/ {
    proxy_pass http://mizan-api:3000;
    proxy_http_version 1.1;
    proxy_buffering off;
    proxy_read_timeout 300s;
  }
  ```

- **Timeouts:** allow 5 minutes on every hop: load balancer, proxy, and your backend's HTTP client. The
  API waits up to `MIZAN_ENGINE_TIMEOUT_MS` (5 minutes) for the engine.
- **The person leaves:** if they close the screen during a stream, the consultation is left in one of two
  states. Either the paper was finished (`GET /v1/consultations/{id}` shows it), or the questions are
  still pending and the same answers can be sent again.
