# Event delivery

How a module delivers the events it declares in `exposes[].events[]`
([exposes.md](exposes.md#events)) to the modules that receive them: the envelope,
the signature, the binding to a target and the delivery rules. The Python helpers
are `papaia_kit.events`; the shared test vectors are
`testing/vectors/events.v1.json` (`papaia.event-vectors/1`), which every
implementation of a sender or a receiver runs unchanged.

## Binding

`exposes.v1` stays as it is: it says which events an entry emits, not who receives
them. The binding sits beside `exposes:` in the module's `papaia-app.yaml` and
belongs to the core's add-on API (generation 23, `events.send` and
`events.receive`); the core's documentation of that API is authoritative for its
fields. The core matches provider and receiver, generates one secret per provider
entry and receiver (32 random bytes, base64), keeps it, and renders the target and
the secret into both bundles. An operator never types a secret, and no receiver
means no target: the provider then sends nothing and reports no error. A receiver
that goes away stops getting events with the next render of the provider's bundle.

The target URL is a base; the provider appends `/<event-name>`. Because each pair
of provider entry and receiver has a secret of its own, a signature binds the event
to that pair: a request replayed to another receiver or for another entry fails
there. The signed content itself (below) is that of Standard Webhooks and does not
repeat the URL.

**Example: archive to workflow.** The Paperless add-on emits `document.added@1` on
its entry `paperless.documents`; Flow receives on `flow.links`.

```yaml
# Paperless add-on (provider)
exposes:
  - id: paperless.documents
    events:
      - {name: document.added, version: 1, ...}   # title, payload_schema, data_class_max
events:
  send:
    - entry: paperless.documents
      url_env: PAPERLESS_EVENTS_TARGET_URL
      secret_env: PAPERLESS_EVENTS_SECRET

# Flow (receiver)
events:
  receive:
    entry: flow.links
    path: /links/{entry_slug}/events
    secret_env_prefix: FLOW_EVENT_SECRET_
```

The core renders `PAPERLESS_EVENTS_TARGET_URL` (Flow's catalog address plus
`/links/paperless-documents/events`) and `PAPERLESS_EVENTS_SECRET` into the Paperless
bundle and the same secret as `FLOW_EVENT_SECRET_PAPERLESS_DOCUMENTS` into Flow's.
When a document is added, the add-on sends:

```http
POST /links/paperless-documents/events/document.added
content-type: application/cloudevents+json
webhook-id: 3f6c1d2e-8a4b-4c7d-9e10-2b5a6f7c8d90
webhook-timestamp: 1765620000
webhook-signature: v1,<base64 HMAC-SHA256>

{"specversion":"1.0","id":"3f6c1d2e-8a4b-4c7d-9e10-2b5a6f7c8d90",
 "source":"paperless.documents","type":"paperless.documents/document.added@1",
 "time":"2025-12-13T10:00:00.000Z","datacontenttype":"application/json",
 "data":{"document_id":4711}}
```

The body is one line on the wire; this exact request is the vector
`core_secret_cloud_event` in `testing/vectors/events.v1.json`.

## Envelope

Each event is one CloudEvents 1.0 event in structured JSON mode, the request body
of one `POST` with `Content-Type: application/cloudevents+json`:

| Attribute | Value |
|---|---|
| `specversion` | `1.0` |
| `id` | the event's id: new for each event, the same for every attempt to deliver it; 1 to 255 printable ASCII characters |
| `source` | the providing entry's id (`paperless.documents`) |
| `type` | `<entry-id>/<event-name>@<version>` (`paperless.documents/document.added@1`) |
| `time` | when the event happened, UTC (`2026-12-13T10:00:00.000Z`) |
| `datacontenttype` | `application/json` |
| `data` | the payload; it matches the event's `payload_schema` and carries nothing above its `data_class_max` (ids and references, a title only where the data class allows it, never document content) |

`papaia_kit.events.cloud_event()` builds this document. A receiver rejects, counts
and logs an event whose `data` does not match `payload_schema` (exposes.md).

## Signature

The headers are those of Standard Webhooks:

| Header | Value |
|---|---|
| `webhook-id` | the CloudEvents `id` |
| `webhook-timestamp` | the time of this attempt, whole Unix seconds |
| `webhook-signature` | `v1,<base64 of HMAC-SHA256>`; several signatures are separated by a space |

The signed content is `<webhook-id>.<webhook-timestamp>.<body>`: the id, a full
stop, the timestamp, a full stop and the exact bytes of the request body. The key is
the secret decoded from base64 (24 to 64 bytes; the core writes 32). A secret
written with the prefix `whsec_` of Standard Webhooks is taken without it.
`papaia_kit.events.sign()` gives the header value, `headers()` all four headers of
one attempt. Sign the bytes that are sent: serialise the event once.

The receiver accepts a request when one `v1` signature in `webhook-signature`
matches one of its secrets and `webhook-timestamp` is no more than 300 seconds away
from its own clock, either way (`papaia_kit.events.verify()`). Signatures of other
versions are ignored. Otherwise it answers `401` and runs nothing. It compares the
signatures in constant time.

**Rotation.** When the core rotates a secret, the provider gets the new secret only;
the receiver gets the new one and, until a stated end, the previous one, and checks
against both. After that end it drops the previous secret. `verify()` takes the list
of secrets for that reason. In the core's rendering the receiver finds them as
`<secret_env_prefix><ENTRY>`, `<secret_env_prefix><ENTRY>_PREVIOUS` and the end of
the window as `<secret_env_prefix><ENTRY>_PREVIOUS_NOT_AFTER` (UTC).

## Delivery

- **At least once.** The provider sends again after a network failure, a timeout,
  `429` or a `5xx` answer, with growing pauses, and gives up only after a bounded
  time it logs. Every attempt carries the same `id`, its own timestamp and a new
  signature.
- **Done** is any `2xx` answer. A `4xx` other than `429` is not repeated: the
  receiver refused the event for good (signature, payload), and the provider logs it.
- **Dedupe.** The receiver keeps the ids it has handled for longer than the provider
  retries and answers a repeated `id` with `2xx` without running it again.
- **Order** is not guaranteed; a receiver that needs it orders by `time`.
- An empty target or an empty secret on the provider's side means: send nothing,
  log it once, no error.
