# Synthetic email fixtures

Every sender, address, job and quantity here is invented. Never add real mail.

| File | Shows |
|---|---|
| `normal.eml` | Two complete material lines |
| `multi-line.eml` | Several lines, job details |
| `missing-units.eml` | A count with no unit |
| `unresolved-quantity.eml` | A vague quantity and a range |
| `correction.eml` | A correction that leaves two readings |
| `unmatched.eml` | Items the synthetic catalog does not carry |
| `non-request.eml` | Nothing requested |
| `follow-up-reply.eml` | A reply to `normal.eml` with a new material line |
| `conflict-redelivery.eml` | Different content for redelivery under `normal.eml`'s source ID |
| `malformed.eml` | Unreadable MIME: preserved, `parse_failed` |
| `attachment.eml` | An attachment, listed but never read |
