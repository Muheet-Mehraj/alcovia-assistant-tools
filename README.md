# Alcovia assistant tools

Run `python3 server.py` with Python 3.11+ and the system time zone database. No package installs or API keys. The server listens on `127.0.0.1:8000` (override with `PORT`). Run `python3 -m unittest -v` separately. Tests use temporary journals and an ephemeral HTTP port.

```sh
curl localhost:8000/tools
curl localhost:8000/tools/list_students -H 'Content-Type: application/json' \
  -d '{"role":"coach","caller_id":"C02","args":{"name":"Aarav"}}'
```

Both Aaravs should appear. Ask which one before using an ID. Tool refusals use HTTP 200 with `ok: false`. `POST /reset` clears the journal and restores the [supplied fixtures](https://github.com/gaurav-alcovia/sde-intern-take-home/tree/ac5355261c2c056b1f7e2952f8df8a464fa22522/data).

## Decisions from the data

- **Access.** The app authenticates the caller as specified. Teens see themselves. Parent and coach links must agree in both directions. All three roles may act within scope. A move derives ownership from its session. Only family summaries leave the service, even for coaches. S010 contains a prompt injection and S012 contains a private disclosure.
- **Evidence.** Dates use the clock in `meta.json`. Progress normalizes day-first dates and lowercase IDs. ST015 has no roadmap and no progress, so those calls return `not_found` and an empty list respectively. L057 explicitly contradicts ST002’s completed prototype. A later quoted “still pending” entry triggers `needs_clarification` without editing the plan.
- **Search.** Current FAQs are selected by audience and newest date per question. Coaches can read internal entries. Exact questions and curated topic patterns support this small corpus. Unrecognized wording may return no matches.
- **Calendar.** Compare instants, preserve source status, collapse identical S057 rows. S006 is past despite its label. Only future scheduled rows are upcoming. Unfiltered results include cancellations. Existing S068 remains visible during the F016 winter break, but new bookings cannot overlap it.
- **Moves.** F017 supersedes F002. Require 12 hours before the original start and count three successful moves per student per IST request month. Require an active student and a different future time with offset. Student and mentor intervals may touch but cannot overlap.
- **Storage.** One process serializes validation, JSONL append and state changes. Restart replays moves. A production deployment would need authenticated ingress, restricted reset, durable transactions and retry keys. Keep this assessment local.
